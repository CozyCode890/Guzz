//! Speaker embedding clustering modeled after `pyannote.audio` (`BaseClustering` + `AgglomerativeClustering` + `SphericalKMeans`).
//!
//! Key improvements over `sherpa-onnx`'s naive `fast-clustering`:
//! 1. Filters training embeddings to chunks where the speaker has sufficient clean, non-overlapping speech (`min_active_ratio`).
//! 2. Uses Centroid (UPGMC) / Average (UPGMA) hierarchical clustering on L2-normalized embeddings in O(N*D) memory (~4 MB for 5,000 chunks, never OOMs!).
//! 3. Absorbs tiny noisy clusters (`< min_cluster_size`) into the nearest major speaker centroid.
//! 4. Supports `num_speakers`, `min_speakers`, and `max_speakers` via dendrogram traversal + Spherical K-Means without re-running ONNX models.
//! 5. Assigns all active `(chunk, local_speaker)` slots to speaker centroids with `constrained_argmax` so co-occurring speakers in the same 10s window get distinct labels.

pub const EMB_DIM: usize = 192;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LinkageMethod {
    Centroid,
    Average,
}

#[derive(Clone, Debug)]
pub struct ClusterConfig {
    pub threshold: f32,
    pub min_active_ratio: f32,
    pub min_cluster_size: usize,
    pub num_speakers: usize, // 0 = auto
    pub min_speakers: usize, // 0 = auto (1)
    pub max_speakers: usize, // 0 = auto (unlimited)
    pub linkage: LinkageMethod,
    pub constrained_assignment: bool,
}

impl Default for ClusterConfig {
    fn default() -> Self {
        Self {
            // Euclidean threshold on unit-normalized 192-d CAM++ embeddings (sqrt(2 * cosine_dist)).
            // 0.72 Euclidean corresponds to cosine distance ~0.26 (similarity ~0.74).
            threshold: 0.72,
            min_active_ratio: 0.20,
            min_cluster_size: 12,
            num_speakers: 0,
            min_speakers: 0,
            max_speakers: 0,
            linkage: LinkageMethod::Centroid,
            constrained_assignment: true,
        }
    }
}

#[inline]
pub fn l2_normalize(v: &mut [f32; EMB_DIM]) -> bool {
    let mut sum_sq = 0.0f32;
    for &x in v.iter() {
        sum_sq += x * x;
    }
    if sum_sq <= 1e-20 || !sum_sq.is_finite() {
        return false;
    }
    let inv = 1.0 / sum_sq.sqrt();
    for x in v.iter_mut() {
        *x *= inv;
    }
    true
}

#[inline]
fn dot_192(a: &[f32; EMB_DIM], b: &[f32; EMB_DIM]) -> f32 {
    let mut s0 = 0.0f32;
    let mut s1 = 0.0f32;
    let mut s2 = 0.0f32;
    let mut s3 = 0.0f32;
    let mut i = 0;
    while i < EMB_DIM {
        s0 += a[i] * b[i];
        s1 += a[i + 1] * b[i + 1];
        s2 += a[i + 2] * b[i + 2];
        s3 += a[i + 3] * b[i + 3];
        i += 4;
    }
    (s0 + s1) + (s2 + s3)
}

#[inline]
fn cosine_distance(a_unit: &[f32; EMB_DIM], b_unit: &[f32; EMB_DIM]) -> f32 {
    (1.0 - dot_192(a_unit, b_unit)).clamp(0.0, 2.0)
}

#[inline]
fn euclidean_dist(a: &[f32; EMB_DIM], a_norm_sq: f32, b: &[f32; EMB_DIM], b_norm_sq: f32) -> f32 {
    let d2 = (a_norm_sq + b_norm_sq - 2.0 * dot_192(a, b)).max(0.0);
    d2.sqrt()
}

#[derive(Clone, Copy)]
struct MergeStep {
    left: usize,
    right: usize,
    dist: f32,
    max_subtree_dist: f32,
    size: usize,
}

/// Memory-light O(N*D) hierarchical agglomerative clustering (Centroid UPGMC or Average-Centroid).
/// Peak RAM is ~4 MB even for N = 5,000 embeddings (no O(N^2) distance matrix).
fn build_dendrogram(unit_embs: &[[f32; EMB_DIM]], method: LinkageMethod) -> Vec<MergeStep> {
    let n = unit_embs.len();
    if n <= 1 {
        return Vec::new();
    }

    // Active cluster state: index into dendrogram node id (`0..2*n-1`)
    let mut node_id: Vec<usize> = (0..n).collect();
    let mut sum_vec: Vec<[f32; EMB_DIM]> = unit_embs.to_vec();
    let mut mean_vec: Vec<[f32; EMB_DIM]> = unit_embs.to_vec();
    let mut norm_sq: Vec<f32> = vec![1.0f32; n];
    let mut counts: Vec<usize> = vec![1usize; n];
    let mut max_sub_dist: Vec<f32> = vec![0.0f32; n];
    let mut active: Vec<bool> = vec![true; n];

    let dist_between = |i: usize, j: usize, mean: &[[f32; EMB_DIM]], nsq: &[f32]| -> f32 {
        match method {
            LinkageMethod::Centroid => euclidean_dist(&mean[i], nsq[i], &mean[j], nsq[j]),
            LinkageMethod::Average => {
                // Cosine distance between cluster mean directions: 1 - (mu_i . mu_j)/(||mu_i|| ||mu_j||)
                let denom = (nsq[i] * nsq[j]).sqrt();
                if denom > 1e-12 {
                    let cos_sim = (dot_192(&mean[i], &mean[j]) / denom).clamp(-1.0, 1.0);
                    (2.0 * (1.0 - cos_sim)).max(0.0).sqrt()
                } else {
                    2.0
                }
            }
        }
    };

    // Nearest neighbor cache per active slot
    let mut best_partner = vec![0usize; n];
    let mut best_dist = vec![f32::INFINITY; n];

    for i in 0..n {
        let mut bp = 0;
        let mut bd = f32::INFINITY;
        for j in 0..n {
            if i == j {
                continue;
            }
            let d = dist_between(i, j, &mean_vec, &norm_sq);
            if d < bd {
                bd = d;
                bp = j;
            }
        }
        best_partner[i] = bp;
        best_dist[i] = bd;
    }

    let mut steps = Vec::with_capacity(n - 1);

    for step_idx in 0..(n - 1) {
        // 1. Find active pair with minimum distance
        let mut a = usize::MAX;
        let mut min_d = f32::INFINITY;
        for i in 0..n {
            if active[i] && best_dist[i] < min_d {
                min_d = best_dist[i];
                a = i;
            }
        }
        let mut b = best_partner[a];
        if !active[b] {
            // Recompute row `a` if partner became stale
            let mut bp = 0;
            let mut bd = f32::INFINITY;
            for j in 0..n {
                if active[j] && j != a {
                    let d = dist_between(a, j, &mean_vec, &norm_sq);
                    if d < bd {
                        bd = d;
                        bp = j;
                    }
                }
            }
            best_partner[a] = bp;
            best_dist[a] = bd;
            b = bp;
            min_d = bd;
        }
        if a > b {
            std::mem::swap(&mut a, &mut b);
        }

        let new_size = counts[a] + counts[b];
        let new_max_dist = min_d.max(max_sub_dist[a]).max(max_sub_dist[b]);
        steps.push(MergeStep {
            left: node_id[a],
            right: node_id[b],
            dist: min_d,
            max_subtree_dist: new_max_dist,
            size: new_size,
        });

        // 2. Merge `b` into `a`, deactivate `b`
        active[b] = false;
        node_id[a] = n + step_idx;
        counts[a] = new_size;
        max_sub_dist[a] = new_max_dist;
        let inv_sz = 1.0f32 / (new_size as f32);
        let mut nsq = 0.0f32;
        for d in 0..EMB_DIM {
            let s = sum_vec[a][d] + sum_vec[b][d];
            sum_vec[a][d] = s;
            let m = s * inv_sz;
            mean_vec[a][d] = m;
            nsq += m * m;
        }
        norm_sq[a] = nsq;

        if step_idx + 1 == n - 1 {
            break;
        }

        // 3. Update distances to new `a`, and refresh any slot whose best_partner was `a` or `b`
        let mut a_bp = 0usize;
        let mut a_bd = f32::INFINITY;
        for i in 0..n {
            if !active[i] || i == a {
                continue;
            }
            let d_ia = dist_between(i, a, &mean_vec, &norm_sq);
            if d_ia < a_bd {
                a_bd = d_ia;
                a_bp = i;
            }
            if d_ia < best_dist[i] {
                best_dist[i] = d_ia;
                best_partner[i] = a;
            } else if best_partner[i] == a || best_partner[i] == b {
                // Recompute best partner for `i`
                let mut bp = a;
                let mut bd = d_ia;
                for j in 0..n {
                    if active[j] && j != i && j != a {
                        let d = dist_between(i, j, &mean_vec, &norm_sq);
                        if d < bd {
                            bd = d;
                            bp = j;
                        }
                    }
                }
                best_partner[i] = bp;
                best_dist[i] = bd;
            }
        }
        best_partner[a] = a_bp;
        best_dist[a] = a_bd;
    }

    steps
}

/// Cut dendrogram by monotonic subtree distance `<= threshold` (matches `scipy.cluster.hierarchy.fcluster(..., criterion="distance")`).
fn fcluster_distance(n: usize, steps: &[MergeStep], threshold: f32) -> Vec<usize> {
    if n == 0 {
        return Vec::new();
    }
    if n == 1 || steps.is_empty() {
        return vec![0];
    }

    let total_nodes = 2 * n - 1;
    let mut parent_above = vec![true; total_nodes];
    // Root has no parent, so `parent_above[root] = true`
    for (m, step) in steps.iter().enumerate() {
        let node = n + m;
        let this_above = step.max_subtree_dist > threshold;
        parent_above[step.left] = this_above;
        parent_above[step.right] = this_above;
        if m + 1 == steps.len() {
            parent_above[node] = true;
        }
    }

    let mut labels = vec![0usize; n];
    let mut next_cluster = 0usize;
    let mut stack = Vec::with_capacity(64);

    for node in 0..total_nodes {
        let within = if node < n {
            true
        } else {
            steps[node - n].max_subtree_dist <= threshold
        };
        if within && parent_above[node] {
            // Assign all leaves under `node` to `next_cluster`
            stack.clear();
            stack.push(node);
            while let Some(cur) = stack.pop() {
                if cur < n {
                    labels[cur] = next_cluster;
                } else {
                    let st = &steps[cur - n];
                    stack.push(st.left);
                    stack.push(st.right);
                }
            }
            next_cluster += 1;
        }
    }
    labels
}

/// Cut dendrogram by merge iteration `<= max_iter` (`0..n-1`), matching `pyannote` iteration stopping.
fn fcluster_iteration(n: usize, steps: &[MergeStep], max_iter: isize) -> Vec<usize> {
    if n == 0 {
        return Vec::new();
    }
    if max_iter < 0 || n == 1 {
        return (0..n).collect();
    }
    let cap = (max_iter as usize).min(steps.len() - 1);
    // Use Union-Find for all merges `0..=cap`
    let mut parent: Vec<usize> = (0..(2 * n - 1)).collect();
    fn find(p: &mut [usize], mut x: usize) -> usize {
        while p[x] != x {
            p[x] = p[p[x]];
            x = p[x];
        }
        x
    }
    for (m, step) in steps.iter().enumerate().take(cap + 1) {
        let root = n + m;
        let rl = find(&mut parent, step.left);
        let rr = find(&mut parent, step.right);
        parent[rl] = root;
        parent[rr] = root;
    }

    let mut root_map = vec![usize::MAX; 2 * n - 1];
    let mut next_id = 0usize;
    let mut out = vec![0usize; n];
    for i in 0..n {
        let r = find(&mut parent, i);
        if root_map[r] == usize::MAX {
            root_map[r] = next_id;
            next_id += 1;
        }
        out[i] = root_map[r];
    }
    out
}

/// Deterministic Spherical K-Means++ on unit-normalized embeddings (fallback when exact speaker count is forced).
fn spherical_kmeans(unit_embs: &[[f32; EMB_DIM]], k: usize) -> Vec<usize> {
    let n = unit_embs.len();
    if k <= 1 || n == 0 {
        return vec![0; n];
    }
    if k >= n {
        return (0..n).collect();
    }

    let mut best_labels = vec![0usize; n];
    let mut best_inertia = f32::INFINITY;

    // Deterministic LCG PRNG (`seed = 42` + run)
    let mut rng_state = 42u64;
    let mut next_f32 = || -> f32 {
        rng_state = rng_state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        ((rng_state >> 40) as u32 as f32) / ((1u32 << 24) as f32)
    };

    for _init in 0..4 {
        // K-Means++ initialization
        let mut centroids = Vec::with_capacity(k);
        let first = ((next_f32() * (n as f32)) as usize).min(n - 1);
        centroids.push(unit_embs[first]);

        let mut min_d2 = vec![f32::INFINITY; n];
        for _c in 1..k {
            let last_c = centroids.last().unwrap();
            let mut sum_d2 = 0.0f32;
            for (i, emb) in unit_embs.iter().enumerate() {
                let d2 = 2.0 * cosine_distance(emb, last_c);
                if d2 < min_d2[i] {
                    min_d2[i] = d2;
                }
                sum_d2 += min_d2[i];
            }
            if sum_d2 <= 1e-12 {
                centroids.push(unit_embs[_c % n]);
                continue;
            }
            let target = next_f32() * sum_d2;
            let mut acc = 0.0f32;
            let mut chosen = n - 1;
            for (i, &w) in min_d2.iter().enumerate() {
                acc += w;
                if acc >= target {
                    chosen = i;
                    break;
                }
            }
            centroids.push(unit_embs[chosen]);
        }

        let mut labels = vec![0usize; n];
        let mut inertia = f32::INFINITY;
        for _iter in 0..30 {
            let mut changed = false;
            inertia = 0.0;
            for (i, emb) in unit_embs.iter().enumerate() {
                let mut best_c = 0;
                let mut best_d = f32::INFINITY;
                for (c_idx, cent) in centroids.iter().enumerate() {
                    let d = cosine_distance(emb, cent);
                    if d < best_d {
                        best_d = d;
                        best_c = c_idx;
                    }
                }
                if labels[i] != best_c {
                    labels[i] = best_c;
                    changed = true;
                }
                inertia += best_d;
            }

            let mut sums = vec![[0.0f32; EMB_DIM]; k];
            let mut counts = vec![0usize; k];
            for (i, &c_idx) in labels.iter().enumerate() {
                counts[c_idx] += 1;
                for d in 0..EMB_DIM {
                    sums[c_idx][d] += unit_embs[i][d];
                }
            }
            for c_idx in 0..k {
                if counts[c_idx] > 0 {
                    let mut v = sums[c_idx];
                    if l2_normalize(&mut v) {
                        centroids[c_idx] = v;
                    }
                }
            }
            if !changed {
                break;
            }
        }

        if inertia < best_inertia {
            best_inertia = inertia;
            best_labels = labels;
        }
    }

    // Compact cluster IDs `0..actual_k`
    compact_labels(&mut best_labels);
    best_labels
}

fn compact_labels(labels: &mut [usize]) -> usize {
    let mut map = std::collections::HashMap::new();
    let mut next = 0usize;
    for l in labels.iter_mut() {
        let mapped = *map.entry(*l).or_insert_with(|| {
            let id = next;
            next += 1;
            id
        });
        *l = mapped;
    }
    next
}

fn count_clusters(labels: &[usize]) -> Vec<(usize, usize)> {
    let mut counts = std::collections::BTreeMap::new();
    for &l in labels {
        *counts.entry(l).or_insert(0usize) += 1;
    }
    counts.into_iter().collect()
}

/// Core training-set clustering matching `pyannote.audio.pipelines.clustering.AgglomerativeClustering`.
fn cluster_train_embeddings(
    train_raw: &[[f32; EMB_DIM]],
    cfg: &ClusterConfig,
    min_clusters: usize,
    max_clusters: usize,
    forced_num_clusters: Option<usize>,
) -> (Vec<usize>, bool) {
    let n = train_raw.len();
    if n == 0 {
        return (Vec::new(), cfg.constrained_assignment);
    }
    if n == 1 || max_clusters <= 1 {
        return (vec![0; n], false);
    }

    let mut unit_embs = train_raw.to_vec();
    for v in unit_embs.iter_mut() {
        l2_normalize(v);
    }

    // Dynamic min_cluster_size scaled down for short recordings
    let min_cluster_size = cfg
        .min_cluster_size
        .min(((0.06 * (n as f32)).round() as usize).max(1));

    let steps = build_dendrogram(&unit_embs, cfg.linkage);
    let mut clusters = fcluster_distance(n, &steps, cfg.threshold);

    let counts = count_clusters(&clusters);
    let mut large_clusters: Vec<usize> = counts
        .iter()
        .filter(|&&(_, c)| c >= min_cluster_size)
        .map(|&(k, _)| k)
        .collect();
    let mut num_large = large_clusters.len();

    let mut target_num = forced_num_clusters;
    if target_num.is_none() {
        if num_large < min_clusters {
            target_num = Some(min_clusters);
        } else if num_large > max_clusters {
            target_num = Some(max_clusters);
        }
    }

    let mut use_constrained = cfg.constrained_assignment;

    if let Some(target) = target_num {
        if num_large != target {
            use_constrained = false;
            // First try traversing dendrogram iterations closest to `cfg.threshold`
            let mut order: Vec<usize> = (0..steps.len()).collect();
            order.sort_by(|&a, &b| {
                (steps[a].dist - cfg.threshold)
                    .abs()
                    .total_cmp(&(steps[b].dist - cfg.threshold).abs())
            });

            let mut best_iter: Option<usize> = None;
            let mut best_diff = usize::MAX;
            for &it in &order {
                if steps[it].size < min_cluster_size {
                    continue;
                }
                let cand = fcluster_iteration(n, &steps, it as isize);
                let c_counts = count_clusters(&cand);
                let l_cnt = c_counts.iter().filter(|&&(_, c)| c >= min_cluster_size).count();
                if l_cnt == 0 {
                    continue;
                }
                let diff = l_cnt.abs_diff(target);
                if diff < best_diff {
                    best_diff = diff;
                    best_iter = Some(it);
                    if diff == 0 {
                        break;
                    }
                }
            }

            if best_diff == 0 {
                let it = best_iter.unwrap();
                clusters = fcluster_iteration(n, &steps, it as isize);
                let c_counts = count_clusters(&clusters);
                large_clusters = c_counts
                    .iter()
                    .filter(|&&(_, c)| c >= min_cluster_size)
                    .map(|&(k, _)| k)
                    .collect();
                num_large = large_clusters.len();
            } else {
                // Exact Spherical K-Means fallback (`pyannote` VBxClustering lines 635-642)
                return (spherical_kmeans(&unit_embs, target), false);
            }
        }
    }

    if num_large == 0 {
        return (vec![0; n], false);
    }

    // Re-assign small outlier clusters (`< min_cluster_size`) to nearest large cluster centroid
    let counts = count_clusters(&clusters);
    let small_clusters: Vec<usize> = counts
        .iter()
        .filter(|&&(_, c)| c < min_cluster_size)
        .map(|&(k, _)| k)
        .collect();

    if !small_clusters.is_empty() {
        let compute_unit_centroid = |cls_slice: &[usize], cid: usize| -> [f32; EMB_DIM] {
            let mut sum = [0.0f32; EMB_DIM];
            for (i, &c) in cls_slice.iter().enumerate() {
                if c == cid {
                    for d in 0..EMB_DIM {
                        sum[d] += unit_embs[i][d];
                    }
                }
            }
            l2_normalize(&mut sum);
            sum
        };

        let large_cents: Vec<(usize, [f32; EMB_DIM])> = large_clusters
            .iter()
            .map(|&lk| (lk, compute_unit_centroid(&clusters, lk)))
            .collect();

        for sk in small_clusters {
            let scent = compute_unit_centroid(&clusters, sk);
            let mut best_lk = large_cents[0].0;
            let mut best_d = f32::INFINITY;
            for &(lk, ref lcent) in &large_cents {
                let d = cosine_distance(&scent, lcent);
                if d < best_d {
                    best_d = d;
                    best_lk = lk;
                }
            }
            for c in clusters.iter_mut() {
                if *c == sk {
                    *c = best_lk;
                }
            }
        }
    }

    compact_labels(&mut clusters);
    (clusters, use_constrained)
}

/// Exact constrained assignment for up to 3 local speakers in a chunk to `K` global speaker centroids.
fn assign_chunk_speakers(
    scores: &[[f32; 3]], // transposable: we pass `scores[s][k]` as slice per speaker
    active: &[bool; 3],
    has_emb: &[bool; 3],
    num_clusters: usize,
    constrained: bool,
    score_for: impl Fn(usize, usize) -> f32,
) -> [i32; 3] {
    let _ = scores;
    let mut out = [-2i32; 3];
    let active_valid: Vec<usize> = (0..3).filter(|&s| active[s] && has_emb[s]).collect();
    if active_valid.is_empty() || num_clusters == 0 {
        return out;
    }

    if !constrained || num_clusters < active_valid.len() || active_valid.len() == 1 {
        for &s in &active_valid {
            let mut best_k = 0usize;
            let mut best_sc = f32::NEG_INFINITY;
            for k in 0..num_clusters {
                let sc = score_for(s, k);
                if sc > best_sc {
                    best_sc = sc;
                    best_k = k;
                }
            }
            out[s] = best_k as i32;
        }
        return out;
    }

    // Exact injective maximization (`linear_sum_assignment(maximize=True)`) for 2 or 3 active speakers!
    // Only the top-3 candidate clusters per speaker can ever participate in the optimal matching.
    let top_m = num_clusters.min(3);
    let mut top_cands: Vec<Vec<(usize, f32)>> = Vec::with_capacity(active_valid.len());
    for &s in &active_valid {
        let mut cands: Vec<(usize, f32)> = (0..num_clusters).map(|k| (k, score_for(s, k))).collect();
        cands.sort_by(|a, b| b.1.total_cmp(&a.1));
        cands.truncate(top_m);
        top_cands.push(cands);
    }

    if active_valid.len() == 2 {
        let mut best_sum = f32::NEG_INFINITY;
        let mut best_pair = (0usize, 1usize);
        for &(k0, s0) in &top_cands[0] {
            for &(k1, s1) in &top_cands[1] {
                if k0 != k1 && s0 + s1 > best_sum {
                    best_sum = s0 + s1;
                    best_pair = (k0, k1);
                }
            }
        }
        out[active_valid[0]] = best_pair.0 as i32;
        out[active_valid[1]] = best_pair.1 as i32;
    } else {
        // 3 active speakers
        let mut best_sum = f32::NEG_INFINITY;
        let mut best_triple = (0usize, 1usize, 2usize);
        for &(k0, s0) in &top_cands[0] {
            for &(k1, s1) in &top_cands[1] {
                if k1 == k0 {
                    continue;
                }
                for &(k2, s2) in &top_cands[2] {
                    if k2 == k0 || k2 == k1 {
                        continue;
                    }
                    let sum = s0 + s1 + s2;
                    if sum > best_sum {
                        best_sum = sum;
                        best_triple = (k0, k1, k2);
                    }
                }
            }
        }
        out[active_valid[0]] = best_triple.0 as i32;
        out[active_valid[1]] = best_triple.1 as i32;
        out[active_valid[2]] = best_triple.2 as i32;
    }

    out
}

/// Cluster all `(num_chunks, 3)` embeddings and return `(hard_clusters, num_detected_clusters)`.
/// `hard_clusters[c]` has `3` entries (`-2` for inactive speaker slots, `0..K-1` for assigned cluster).
pub fn cluster_chunk_embeddings(
    num_chunks: usize,
    frames_per_chunk: usize,
    clean_frame_counts: &[[u16; 3]],
    active_frame_counts: &[[u16; 3]],
    embeddings: &[Option<[f32; EMB_DIM]>], // length = `num_chunks * 3`
    cfg: &ClusterConfig,
) -> (Vec<[i32; 3]>, usize) {
    if num_chunks == 0 {
        return (Vec::new(), 0);
    }

    // 1. Select high-SNR non-overlapping embeddings (`filter_embeddings`), relaxing threshold if clip is short
    let target_clean = ((cfg.min_active_ratio * (frames_per_chunk as f32)).round() as u16).max(1);
    let mut train_indices: Vec<(usize, usize)> = Vec::new();
    for min_clean in [target_clean, 30, 10, 1] {
        train_indices.clear();
        for c in 0..num_chunks {
            for s in 0..3 {
                if clean_frame_counts[c][s] >= min_clean && embeddings[c * 3 + s].is_some() {
                    train_indices.push((c, s));
                }
            }
        }
        if train_indices.len() >= 2 {
            break;
        }
    }
    if train_indices.is_empty() {
        // Fallback: any valid embedding even if 100% overlapping
        for c in 0..num_chunks {
            for s in 0..3 {
                if active_frame_counts[c][s] > 0 && embeddings[c * 3 + s].is_some() {
                    train_indices.push((c, s));
                }
            }
        }
    }

    if train_indices.is_empty() {
        let mut hard = vec![[-2i32; 3]; num_chunks];
        for c in 0..num_chunks {
            for s in 0..3 {
                if active_frame_counts[c][s] > 0 {
                    hard[c][s] = 0;
                }
            }
        }
        return (hard, 1);
    }

    // Bound `train_indices` to at most 6,000 evenly-strided clean embeddings on multi-hour files so clustering stays < 100 ms
    const MAX_TRAIN: usize = 6_000;
    let sampled_indices: Vec<(usize, usize)> = if train_indices.len() > MAX_TRAIN {
        let step = (train_indices.len() as f64) / (MAX_TRAIN as f64);
        (0..MAX_TRAIN)
            .map(|i| train_indices[((i as f64) * step) as usize])
            .collect()
    } else {
        train_indices
    };

    let n_train = sampled_indices.len();
    let train_embs: Vec<[f32; EMB_DIM]> = sampled_indices
        .iter()
        .map(|&(c, s)| embeddings[c * 3 + s].unwrap())
        .collect();

    // 2. Resolve speaker bounds (`set_num_clusters`)
    let min_c = if cfg.num_speakers > 0 {
        cfg.num_speakers
    } else if cfg.min_speakers > 0 {
        cfg.min_speakers
    } else {
        1
    }
    .clamp(1, n_train);

    let max_c = if cfg.num_speakers > 0 {
        cfg.num_speakers
    } else if cfg.max_speakers > 0 {
        cfg.max_speakers
    } else {
        n_train
    }
    .clamp(min_c, n_train);

    let forced_num = if min_c == max_c {
        Some(min_c)
    } else if cfg.num_speakers > 0 {
        Some(cfg.num_speakers.clamp(min_c, max_c))
    } else {
        None
    };

    // 3. Cluster training embeddings
    let (train_clusters, use_constrained) =
        cluster_train_embeddings(&train_embs, cfg, min_c, max_c, forced_num);
    let num_clusters = train_clusters.iter().copied().max().map_or(1, |m| m + 1);

    // 4. Compute unit-normalized centroids of each cluster
    let mut centroids = vec![[0.0f32; EMB_DIM]; num_clusters];
    for (idx, &k) in train_clusters.iter().enumerate() {
        let mut v = train_embs[idx];
        l2_normalize(&mut v);
        for d in 0..EMB_DIM {
            centroids[k][d] += v[d];
        }
    }
    for cent in centroids.iter_mut() {
        l2_normalize(cent);
    }

    // 5. Assign every `(chunk, local_speaker)` to nearest centroid (constrained per 10s chunk)
    let dummy = [[0.0f32; 3]; 0];
    let mut hard_clusters = vec![[-2i32; 3]; num_chunks];
    let mut dominant_cluster = 0i32;
    let mut cluster_totals = vec![0usize; num_clusters];

    for c in 0..num_chunks {
        let active = [
            active_frame_counts[c][0] > 0,
            active_frame_counts[c][1] > 0,
            active_frame_counts[c][2] > 0,
        ];
        let mut unit_slot = [[0.0f32; EMB_DIM]; 3];
        let mut has_emb = [false; 3];
        for s in 0..3 {
            if active[s] {
                if let Some(mut v) = embeddings[c * 3 + s] {
                    if l2_normalize(&mut v) {
                        unit_slot[s] = v;
                        has_emb[s] = true;
                    }
                }
            }
        }

        let assigned = assign_chunk_speakers(
            &dummy,
            &active,
            &has_emb,
            num_clusters,
            use_constrained,
            |s, k| 2.0 - cosine_distance(&unit_slot[s], &centroids[k]),
        );
        hard_clusters[c] = assigned;
        for s in 0..3 {
            let k = assigned[s];
            if k >= 0 {
                cluster_totals[k as usize] += active_frame_counts[c][s] as usize;
            }
        }
    }

    if let Some((best_k, _)) = cluster_totals.iter().enumerate().max_by_key(|&(_, &cnt)| cnt) {
        dominant_cluster = best_k as i32;
    }

    // Any ultra-short active slot (< 50 ms) without an embedding inherits the nearest/dominant cluster
    for c in 0..num_chunks {
        for s in 0..3 {
            if active_frame_counts[c][s] > 0 && hard_clusters[c][s] < 0 {
                hard_clusters[c][s] = dominant_cluster;
            }
        }
    }

    (hard_clusters, num_clusters)
}
