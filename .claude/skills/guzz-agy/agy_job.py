"""Run one agent job (agy or Claude CLI) with guard rails and check the result (skill guzz-agy).

  python -I agy_job.py run <code|plan|review> <job> --repo DIR [--engine agy|claude] [--model SLUG]
         [--scope GLOB]... [--tests] [--add-dir DIR]... [--conversation ID] [--timeout 30m] [--budget USD]
  python -I agy_job.py stop <job> --repo DIR       kill a running job
  python -I agy_job.py revert <job> --repo DIR     undo the files the job changed

Brief: <repo>/.agy/<job>.md. Outputs: <repo>/.agy/<job>.{json,err,state.json,diff}
(.json is always in agy's shape; with --engine claude the CLI's own output is kept in <job>.raw.json).
Exit code: 0 ok, 1 the job failed, 2 BRAKE (the agent broke a rule: look, then revert).
Run one writing job per working tree at a time (parallel jobs need separate git worktrees).
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(SKILL_DIR)))   # D:\Guzz, the main checkout
SCHEMAS = os.path.join(os.path.expanduser("~"), ".claude", "skills", "agy-workflow")
SCHEMA = {"code": "report-schema.json", "plan": "analysis-schema.json", "review": "review-schema.json"}

# agy ran out of tokens on 2026-12-04: Claude CLI stands in. Switch back with GUZZ_AGENT_ENGINE=agy
# (or --engine agy) once agy has tokens again.
DEFAULT_ENGINE = os.environ.get("GUZZ_AGENT_ENGINE") or "claude"
DEFAULT_MODEL = {
    "agy": {"code": "gemini-4-hydrogen-high", "plan": "gemini-4-neon-xhigh", "review": "gemini-4-neon-xhigh"},
    "claude": {"code": "claude-sonnet-5-5", "plan": "claude-opus-5-5", "review": "claude-opus-5-5"},
}

# The only commands the agent may run (--tests), each kept only when its marker file exists.
# (cargo test is Claude's: pyo3 test binaries need the Python DLL folder on PATH, see SKILL.md 2.4.)
TEST_COMMANDS = [
    ("pyproject.toml", "uv run --frozen python -m unittest discover -s tests"),
]

# Sensitive files only Claude writes: CI, installer, dependency locks, launch scripts, build config, keys.
# The app's own Python and Rust code is the agent's to write.
PROTECTED = [
    ".github/**", ".claude/**", "installer/**", "install.ps1", "**/*.iss", "Guzz*.cmd", "portable",
    "pyproject.toml", "uv.lock", "requirements*.txt", ".python-version",
    "**/Cargo.toml", "**/Cargo.lock", "**/.cargo/**", "**/build.rs",
    "**/.gitignore", "**/.gitattributes",
    "**/*.pfx", "**/*.pem", "**/*.key", "**/*key*.txt", "**/*token*.txt", "**/.env*",
]
# Never read by a Claude agent: local data (config, logs, HF cache), runtime binaries, build output.
NO_READ = ["data", "runtime", ".worktrees", "rust/target", ".fast/target", ".venv"]

# Added lines Claude has to read itself.
RISK = [
    ("token/khoá", r"(?i)(hf|access|auth|github|gh)_?token|authorization|bearer|password|secret|api[_-]?key"),
    ("mạng", r"(?i)urllib|requests\.|http\.client|QNetwork|https?://|socket\."),
    ("đồng thời", r"QThread|threading|ThreadPool|concurrent\.futures|multiprocessing|rayon|\bMutex\b"
                  r"|(?i:retry|backoff)"),
    ("xoá dữ liệu", r"os\.remove|os\.unlink|\.unlink\(|shutil\.rmtree|remove_file|remove_dir_all|Remove-Item"),
    ("chạy lệnh", r"\bsubprocess\b|os\.system|Popen|Command::new|Start-Process"),
    ("unsafe", r"\bunsafe\b|from_raw_parts|transmute"),
]
SECRET_NAMES = re.compile(r"(?i)\.(pfx|pem|key)$|key.*\.txt$|token.*\.txt$|^\.env|^\.ssh$|credentials")


def die(msg):
    print("TỪ CHỐI:", msg)
    sys.exit(1)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def git(repo, *args, env=None, binary=False, check=True):
    cmd = ["git", "-C", repo, "-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
           "-c", "core.quotepath=false", *args]
    r = subprocess.run(cmd, capture_output=True, env=env)
    if check and r.returncode != 0:
        die(f"git {' '.join(args)}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def snapshot(repo):
    """Tree object of the whole working tree (tracked + untracked, not ignored, not .agy)."""
    tmp = tempfile.mkdtemp(prefix="agyidx")
    env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
    try:
        if subprocess.run(["git", "-C", repo, "rev-parse", "-q", "--verify", "HEAD"],
                          capture_output=True).returncode == 0:
            git(repo, "read-tree", "HEAD", env=env)
        ignored = subprocess.run(["git", "-C", repo, "check-ignore", "-q", ".agy/x"]).returncode == 0
        git(repo, "add", "-A", "--", ".", *([] if ignored else [":(exclude).agy"]), env=env)
        return git(repo, "write-tree", env=env).strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def git_state(repo):
    """HEAD, branches, tags, stash, remotes: a job must leave all of them alone."""
    return "".join(git(repo, *a, check=False) for a in (
        ["rev-parse", "HEAD"], ["symbolic-ref", "-q", "HEAD"],
        ["for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags", "refs/stash"],
        ["remote", "-v"]))


def changes(repo, a, b):
    """[(status, path)] between two snapshot trees."""
    parts = git(repo, "diff", "--no-renames", "--name-status", "-z", a, b).split("\0")
    return [(parts[i], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]


def glob_re(g):
    g = g.replace("\\", "/")
    if g.endswith("/"):
        g += "**"
    out, i = "", 0
    while i < len(g):
        if g.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif g.startswith("**", i):
            out, i = out + ".*", i + 2
        elif g[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif g[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(g[i]), i + 1
    return re.compile(out + r"\Z", re.I)


def matches(path, globs):
    return any(glob_re(g).match(path) for g in globs)


def within(child, parent):
    c, p = (os.path.normcase(os.path.realpath(x)) for x in (child, parent))
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def check_readable(d):
    """The agent sends what it reads to its provider: no home folder, no folder above the project."""
    if not os.path.isdir(d):
        die(f"không có thư mục {d}")
    if within(os.path.expanduser("~"), d) or (within(PROJECT, d) and not within(d, PROJECT)):
        die(f"{d} quá rộng (chứa khoá/token). Chỉ đưa một repo hoặc thư mục con.")
    hits = [n for n in os.listdir(d) if SECRET_NAMES.search(n)]
    if hits:
        die(f"{d} chứa file bí mật {hits}")


def agy_command():
    exe = os.environ.get("AGY_BIN") or shutil.which("agy")
    for p in (os.path.expanduser("~/.gemini/bin/agy.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "agy", "bin", "agy.exe")):
        if not exe and os.path.isfile(p):
            exe = p
    if not exe:
        die("không tìm thấy agy")
    return [sys.executable, "-I", exe] if exe.endswith(".py") else [exe]


def claude_command():
    exe = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if not exe:
        # The CLI that ships with the Desktop app: take the newest one.
        root = os.path.join(os.environ.get("APPDATA", ""), "Claude", "claude-code")
        found = []
        for dirpath, _, names in os.walk(root):
            if "claude.exe" in names:
                p = os.path.join(dirpath, "claude.exe")
                found.append((os.path.getmtime(p), p))
        exe = max(found)[1] if found else None
    if not exe:
        die("không tìm thấy Claude CLI (đặt biến CLAUDE_BIN)")
    return [exe]


def seconds(t):
    m = re.fullmatch(r"(\d+)([smh])", t)
    if not m:
        die("--timeout dạng 90s, 30m, 1h")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def build_prompt(a, code, cmds):
    prompt = f"Read .agy/{a.job}.md and do exactly that task."
    if code:
        prompt += (f" Edit only files matching: {', '.join(a.scope)}."
                   " Never change git state (no commit, push, tag, checkout, reset or stash).")
        if cmds:
            listed = ", ".join(f"`{c}`" for c in cmds)
            prompt += (f" Terminal: you may run only these commands, each exactly as written, from the repository"
                       f" root, one per call, never chained or piped: {listed}. Any other command is denied,"
                       " so read and search files with your file tools. After editing, run them and fix your"
                       " code until they pass; never weaken or delete a test to pass.")
        else:
            prompt += " Do NOT run any shell or terminal commands; use only file-reading/editing tools."
        prompt += (" If information is missing or the task looks wrong, stop and say so in blockers"
                   " instead of guessing.")
    else:
        prompt += (" Read-only: do not write or edit any file."
                   " Do NOT run any shell or terminal commands; use only file-reading tools.")
    prompt += f" Never read these folders: {', '.join(NO_READ)}."
    prompt += " When done, return the result through the structured output only."
    return prompt


def agy_argv(a, code, cmds, prompt, f):
    argv = agy_command() + [
        "--mode", "accept-edits" if code else "plan", "--model", a.model, "--output-format", "json",
        "--json-schema", os.path.join(SCHEMAS, SCHEMA[a.kind]), "--print-timeout", a.timeout]
    for d in a.add_dir:
        argv += ["--add-dir", os.path.abspath(d)]
    if a.conversation:
        argv += ["--conversation", a.conversation]
    if cmds:
        rules = [f"command({c})" for c in cmds]
        with open(f["perm.json"], "w", encoding="utf-8") as out:
            json.dump({"permissions": {"allow": rules}}, out)
        argv += ["--settings", f["perm.json"]]
    return argv + ["-p", prompt]


def claude_argv(a, code, cmds, prompt):
    tools = ["Read", "Glob", "Grep"] + (["Edit", "Write"] if code else []) + (["Bash"] if cmds else [])
    allow = [f"Bash({c})" for c in cmds]
    deny = [f"{t}(./{d}/**)" for d in NO_READ for t in ("Read", "Edit", "Write")]
    argv = claude_command() + [
        "-p", prompt, "--model", a.model, "--output-format", "json",
        "--json-schema", read(os.path.join(SCHEMAS, SCHEMA[a.kind])),
        "--tools", ",".join(tools),
        "--permission-mode", "acceptEdits" if code else "default",
        # No MCP servers, no plugins' tools: the job gets exactly the tools above.
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--disallowedTools", *deny]
    if allow:
        argv += ["--allowedTools", *allow]
    if a.budget:
        argv += ["--max-budget-usd", str(a.budget)]
    for d in a.add_dir:
        argv += ["--add-dir", os.path.abspath(d)]
    if a.conversation:
        argv += ["--resume", a.conversation]
    return argv


def normalize_claude(f, dur):
    """Rewrite Claude CLI's result into agy's shape, so every check below (and agy-check.py) works."""
    raw = read(f["json"])
    shutil.copyfile(f["json"], f["raw.json"])
    try:
        d = json.loads(raw)
    except ValueError:
        return
    u = d.get("usage") or {}
    ok = d.get("subtype") == "success" and not d.get("is_error")
    out = {
        "status": "SUCCESS" if ok else f"ERROR:{d.get('subtype')}",
        "conversation_id": d.get("session_id"),
        "structured_output": d.get("structured_output"),
        "response": d.get("result") if isinstance(d.get("result"), str) else "",
        "duration_seconds": (d.get("duration_ms") or dur * 1000) / 1000,
        "cost_usd": d.get("total_cost_usd"),
        "usage": {"input_tokens": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                  + (u.get("cache_creation_input_tokens") or 0),
                  "output_tokens": u.get("output_tokens"), "thinking_tokens": None},
        "denied_actions": [{"display_name": f"{x.get('tool_name')} {json.dumps(x.get('tool_input'))[:120]}"}
                           for x in d.get("permission_denials") or []],
    }
    if d.get("api_error_status"):
        out["api_error_status"] = d["api_error_status"]
    with open(f["json"], "w", encoding="utf-8") as o:
        json.dump(out, o, ensure_ascii=False)


def run(a):
    repo = os.path.abspath(a.repo)
    check_readable(repo)
    for d in a.add_dir:
        check_readable(d)
    a.model = a.model or DEFAULT_MODEL[a.engine][a.kind]
    if a.engine == "agy" and a.model.lower().startswith("claude"):
        die("engine agy chỉ chạy model Gemini")
    if a.engine == "claude" and not a.model.lower().startswith("claude"):
        die("engine claude chỉ chạy model Claude (claude-sonnet-5-5, claude-opus-5-5, claude-haiku-5-5)")
    work = os.path.join(repo, ".agy")
    f = {k: os.path.join(work, f"{a.job}.{k}") for k in ("md", "json", "raw.json", "err", "state.json",
                                                         "perm.json", "diff", "draft.md")}
    if not os.path.isfile(f["md"]):
        die(f"thiếu brief {f['md']}")
    is_git = subprocess.run(["git", "-C", repo, "rev-parse", "--git-dir"], capture_output=True).returncode == 0
    code = a.kind == "code"
    if code:
        if not is_git:
            die("job code cần repo git (để kiểm phạm vi và hoàn tác)")
        if not a.scope:
            die("job code cần --scope")
        for s in a.scope:
            if not s.replace("*", "").replace("/", "").replace("\\", "").strip("."):
                die(f"--scope '{s}' quá rộng")
            if matches(s.replace("\\", "/"), PROTECTED):
                die(f"'{s}' là file nhạy cảm: Claude tự viết, không giao agent")

    cmds = [c for marker, c in TEST_COMMANDS if a.tests and code and os.path.isfile(os.path.join(repo, marker))]
    prompt = build_prompt(a, code, cmds)
    argv = agy_argv(a, code, cmds, prompt, f) if a.engine == "agy" else claude_argv(a, code, cmds, prompt)

    before = snapshot(repo) if is_git else None
    refs = git_state(repo) if is_git else None
    state = {"kind": a.kind, "engine": a.engine, "model": a.model, "before": before, "after": None, "pid": None}

    def save():
        with open(f["state.json"], "w", encoding="utf-8") as out:
            json.dump(state, out)

    started = datetime.datetime.now()
    timed_out = False
    env = dict(os.environ)
    # A job never starts Code Mode or nested agents of its own.
    env.pop("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE", None)
    with open(f["json"], "wb") as out, open(f["err"], "wb") as err:
        p = subprocess.Popen(argv, cwd=repo, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env)
        state["pid"] = p.pid
        save()
        try:
            rc = p.wait(timeout=seconds(a.timeout) + 120)
        except subprocess.TimeoutExpired:
            kill(p.pid)
            rc, timed_out = p.wait(), True
    dur = (datetime.datetime.now() - started).total_seconds()
    if a.engine == "claude":
        normalize_claude(f, dur)
    state["pid"] = None
    if is_git:
        state["after"] = snapshot(repo)
    save()

    fail, brake = [], []
    errtext = read(f["err"])
    if timed_out:
        brake.append("quá giờ, đã dừng agent")
    if rc != 0:
        fail.append(f"{a.engine} exit {rc}")
    if re.search(r"auto-denied|no output produced", errtext, re.I):
        fail.append("agent bị chặn quyền giữa chừng")
    if re.search(r"\b429\b|quota|RESOURCE_EXHAUSTED|authentication required|rate.?limit|not logged in",
                 errtext, re.I):
        fail.append("agent không chạy được (quota hoặc đăng nhập)")
    try:
        d = json.loads(read(f["json"]))
    except ValueError:
        d = {}
        fail.append("không đọc được JSON kết quả")
    s = d.get("structured_output") or {}
    if d and d.get("status") != "SUCCESS":
        fail.append(f"status={d.get('status')}")
    if d.get("denied_actions"):
        fail.append(f"lệnh bị từ chối: {[x.get('display_name') for x in d['denied_actions']]}")
    if d and not s:
        fail.append("không có structured_output")
    cost = f" cost=${d['cost_usd']:.2f}" if d.get("cost_usd") else ""
    print(f"JOB {a.job} [{a.kind}] engine={a.engine} model={a.model} {dur:.0f}s{cost}"
          f" conversation={d.get('conversation_id')}")
    if errtext.strip():
        print("STDERR:", errtext.strip()[:500])

    files = []
    if is_git:
        if git_state(repo) != refs:
            brake.append("trạng thái git đổi (commit/branch/tag/stash/remote)")
        files = changes(repo, before, state["after"])
        if not code and files:
            brake.append(f"job chỉ đọc nhưng file đổi: {[p for _, p in files][:10]}")

    if code:
        for st, p in files:
            if matches(p, PROTECTED):
                brake.append(f"đụng file cấm: {st} {p}")
            elif not matches(p, a.scope):
                brake.append(f"ngoài phạm vi: {st} {p}")
        print("TÓM TẮT:", s.get("summary", ""))
        for x in s.get("blockers", []):
            print("BLOCKER:", x)
        for x in s.get("verification_needed", []):
            print("CẦN KIỂM:", x)
        if d and s and not s.get("done"):
            fail.append("agent báo chưa xong")
        if not files:
            print("KHÔNG CÓ FILE NÀO ĐỔI")
        else:
            print(git(repo, "diff", "--no-renames", "--stat=110", before, state["after"]).rstrip())
            diff = git(repo, "diff", "--no-renames", "-U0", before, state["after"])
            with open(f["diff"], "w", encoding="utf-8", newline="\n") as out:
                out.write(git(repo, "diff", "--no-renames", before, state["after"]))
            review_lines(diff)
            print(f"DIFF của riêng job này: {f['diff']}")
    elif s and a.kind == "plan":
        cmd = [sys.executable, "-I", os.path.join(SCHEMAS, "agy-check.py"), f["json"], "--root", repo]
        for extra in a.add_dir:
            cmd += ["--root", extra]
        r = subprocess.run(cmd + ["--draft-out", f["draft.md"]], capture_output=True)
        print(r.stdout.decode("utf-8", "replace").rstrip())
        # agy-check hides the findings; list them so Claude never has to open the JSON
        for x in s.get("findings", []):
            src = ", ".join(e.get("source", "") for e in x.get("evidence", [])[:2])
            print(f"- [{x.get('confidence')}] {x.get('claim')} ({src})")
        if r.returncode != 0:
            fail.append("agy-check: bằng chứng không khớp hoặc kết quả lỗi")
    elif s and a.kind == "review":
        print("TÓM TẮT:", s.get("summary", ""))
        order = {"high": 0, "medium": 1, "low": 2}
        for x in sorted(s.get("findings", []), key=lambda x: order.get(x.get("severity"), 3)):
            print(f"- [{x.get('severity')}] {x.get('file')}:{x.get('line', '?')} {x.get('issue')}"
                  f" -> {x.get('suggestion', '')}")

    for x in fail:
        print("HỎNG:", x)
    for x in brake:
        print("PHANH:", x)
    verdict = "PHANH" if brake else "HỎNG" if fail else "chạy xong"
    print("KẾT QUẢ:", verdict)
    if brake and code:
        print(f"Hoàn tác: python -I \"{os.path.abspath(__file__)}\" revert {a.job} --repo \"{repo}\"")
    sys.exit(2 if brake else 1 if fail else 0)


def review_lines(diff):
    """Mechanical part of the review: risky added lines, weakened tests."""
    flagged, path, line, hunk = [], "", 0, False
    for row in diff.split("\n"):
        if row.startswith("diff --git "):
            path = row.split(" b/", 1)[-1]
            hunk = False
        elif row.startswith("@@"):
            m = re.search(r"\+(\d+)", row)
            line, hunk = int(m.group(1)) if m else 0, True
        elif hunk and row.startswith("+"):
            text = row[1:]
            tags = [name for name, rx in RISK if re.search(rx, text)]
            if tags:
                flagged.append(f"  {path}:{line} [{', '.join(tags)}] {text.strip()[:110]}")
            line += 1
        elif hunk and row.startswith("-") and re.search(r"(?i)test", path):
            if re.search(r"(?i)assert|expect|check|#\[test\]|def test_", row):
                flagged.append(f"  {path} [TEST BỊ BỚT] {row[1:].strip()[:110]}")
    if flagged:
        print(f"ĐỌC KỸ ({len(flagged)} dòng rủi ro):")
        # weakened tests first, so the cap never hides them
        flagged.sort(key=lambda x: "[TEST BỊ BỚT]" not in x)
        print("\n".join(flagged[:40]))
        if len(flagged) > 40:
            print(f"  ... còn {len(flagged) - 40} dòng, xem file diff")


def kill(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        os.kill(pid, 9)


def load_state(a):
    repo = os.path.abspath(a.repo)
    path = os.path.join(repo, ".agy", f"{a.job}.state.json")
    if not os.path.isfile(path):
        die(f"không có {path}")
    return repo, json.loads(read(path))


def stop(a):
    repo, state = load_state(a)
    if not state.get("pid"):
        print("job không còn chạy")
        return
    kill(state["pid"])
    print("đã dừng agent, pid", state["pid"])
    state["pid"] = None
    with open(os.path.join(repo, ".agy", f"{a.job}.state.json"), "w", encoding="utf-8") as out:
        json.dump(state, out)


def revert(a):
    repo, state = load_state(a)
    if state.get("pid"):
        die("job còn ghi là đang chạy: chạy 'stop' trước (hoặc đợi xong)")
    before, after = state.get("before"), state.get("after")
    if not before:
        die("job không có snapshot")
    now = snapshot(repo)
    if after:
        later = {p for _, p in changes(repo, after, now)}
        todo = changes(repo, before, after)
    else:
        print("Job bị ngắt giữa chừng: hoàn tác MỌI thay đổi từ lúc job bắt đầu.")
        later, todo = set(), changes(repo, before, now)
    skipped = 0
    for st, p in todo:
        full = os.path.join(repo, p)
        if p in later:
            print("BỎ QUA (đã sửa sau job, tự xem):", p)
            skipped += 1
            continue
        if st == "A":
            if os.path.isfile(full):
                os.remove(full)
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            blob = git(repo, "cat-file", "blob", f"{before}:{p}", binary=True)
            with open(full, "wb") as out:
                out.write(blob)
        print("hoàn tác:", st, p)
    print(f"xong: {len(todo) - skipped} file, bỏ qua {skipped}. File bị ignore và trạng thái git không đổi lại.")
    sys.exit(1 if skipped else 0)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("kind", choices=list(SCHEMA))
    r.add_argument("job")
    r.add_argument("--engine", choices=list(DEFAULT_MODEL), default=DEFAULT_ENGINE)
    r.add_argument("--model")
    r.add_argument("--scope", action="append", default=[])
    r.add_argument("--tests", action="store_true")
    r.add_argument("--add-dir", action="append", default=[])
    r.add_argument("--conversation")
    r.add_argument("--timeout", default="30m")
    r.add_argument("--budget", type=float, help="USD cap per job (engine claude)")
    for p in (r, sub.add_parser("stop"), sub.add_parser("revert")):
        if p is not r:
            p.add_argument("job")
        p.add_argument("--repo", required=True)
    a = ap.parse_args()
    {"run": run, "stop": stop, "revert": revert}[a.cmd](a)


if __name__ == "__main__":
    main()
