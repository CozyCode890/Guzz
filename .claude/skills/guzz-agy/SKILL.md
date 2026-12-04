---
name: guzz-agy
description: Agent con (agy, tạm thời là Claude CLI) làm, Claude giám sát, trong D:\Guzz và các worktree của nó. Dùng TRƯỚC khi lập plan, viết hoặc sửa code, test, tài liệu quá 10 dòng, điều tra lỗi, review hoặc phát hành. Không cần cho hỏi đáp, đọc, build, commit và sửa vặt.
---

# Agent con làm, Claude giám sát

Mục đích là **tiết kiệm token của Claude phiên chính**: agent con đọc nhiều và viết code; Claude hiểu yêu cầu,
quyết định, kiểm tra. Skill này thay `agy-workflow` trong Guzz, đừng nạp skill đó.

**Engine.** agy hết token từ 2026-12-04, nên script mặc định chạy **Claude CLI** (`--engine claude`). Có token lại
thì đặt `GUZZ_AGENT_ENGINE=agy` hoặc truyền `--engine agy`; mọi thứ khác giữ nguyên. Claude CLI ở chế độ `-p` không
có Code Mode (không có tool REPL), và job không được mở Code Mode hay agent lồng nhau.

## 1. Ai viết

| Tình huống | Ai làm |
|---|---|
| Hỏi đáp, đọc ngắn, build, commit, phát hành | Claude |
| Sửa ≤ 10 dòng đã rõ (không cắt một thay đổi lớn thành nhiều lần) | Claude |
| File nhạy cảm: CI (`.github`), installer (`installer/`, `install.ps1`, `*.iss`), `pyproject.toml`, `uv.lock`, `Cargo.toml`, `.cargo`, `Guzz*.cmd`, `.claude`, khoá | Claude viết, agent chỉ đọc và review. Script chặn theo đường dẫn |
| Code đụng API key, HF token, mạng, xoá file người dùng | Agent viết được, nhưng script đánh dấu ĐỌC KỸ: Claude tự đọc từng dòng |
| Agent hỏng 2 lần ở cùng một bước (`revert` trước), hoặc không chạy được (quota, đăng nhập, crash) | Báo một dòng, Claude làm thay |
| Code Python, Rust, test, tài liệu còn lại | **agent** (mục 2) |

## 2. Các bước

Việc một bước, đã biết chỗ sửa: chỉ làm bước 3 và 4. Tính năng mới, lỗi khó, phải đọc nhiều: làm từ bước 1.

1. **Khảo sát bằng job `plan`** trước khi Claude đọc mã. Kết quả là chưa kiểm chứng: chỉ đối chiếu điểm quyết định
   (interface, luồng chạy, gọi Google AI, định dạng file kết quả) bằng grep hoặc đọc đoạn ngắn; không khảo sát lại.
   Không đồng ý thì gửi ý kiến đánh số kèm `file:dòng` bằng `--conversation`, tối đa 2 vòng, rồi Claude quyết
   (đụng tới thứ người dùng cảm nhận được thì hỏi người dùng).
2. **Chốt plan.** Hỏi người dùng trắc nghiệm (AskUserQuestion) tới khi hết mơ hồ. Ghi `<repo>/.agy/plan-<tên>.md`:
   quyết định (kèm lý do chỗ bác agent); các bước (file, tiêu chí xong, model); ước lượng số job, số phút, số tiền
   (engine claude). **Chưa chốt thì chưa viết code.**
3. **Code**: mỗi bước một job `code`, mỗi worktree một job một lúc. Job đang chạy thì không sửa hay commit trong
   worktree đó. Hai việc song song thật thì mỗi việc một worktree (`D:\Guzz\.worktrees\<tên>`).
4. **Kiểm** xong mới giao bước sau:
   - Đọc các dòng HỎNG, PHANH, BLOCKER, CẦN KIỂM, ĐỌC KỸ. Test bị bớt hoặc nới lỏng để qua là lỗi.
   - Không tin "done". Tại gốc worktree chạy `uv run --frozen python -m unittest discover -s tests`; đổi Rust thì
     Claude tự chạy `.\rust\build.ps1 -Test` (build `.pyd` + `cargo test`; test pyo3 cần thư mục DLL của Python
     trong PATH, nên agent không được chạy lệnh này). Gộp một lần cho các bước liên quan.
   - Thư mục build (`rust/target`, `.venv`) phải nằm trong `.gitignore`, không thì job bị PHANH "ngoài phạm vi".
   - Đọc `<repo>/.agy/<job>.diff` ở phần rủi ro: luồng nền Qt, gọi Google AI và hạn mức, đọc/ghi file người dùng,
     `unsafe` và FFI trong Rust.
   - Hành vi trên giao diện hay với audio thật: chạy thử; chưa thử thì nói là chưa thử.
5. **Trước phát hành**: `git -C <repo> diff --output=.agy/release.diff <tag trước> HEAD`, rồi job `review` file đó
   bằng model khác với model đã viết (code bằng Sonnet thì review bằng Opus; có agy thì review bằng Gemini).
   Xác minh từng phát hiện; sửa hoặc ghi lý do bỏ qua.

## 3. Chạy job

Chỉ gọi agent qua script. Viết brief vào `<repo>/.agy/<job>.md`, chạy nền, đợi thông báo:

```powershell
python -I "D:\Guzz\.claude\skills\guzz-agy\agy_job.py" run code <job> --repo "D:\Guzz\.worktrees\<tên>" --scope "<glob file được sửa>" --tests
```

- `code` ghi file: bắt buộc `--scope` (lặp được, càng hẹp càng tốt); `--tests` cho agent chạy đúng các lệnh kiểm
  tra ở mục 2.4 và sửa tới khi qua. `plan` và `review` chỉ đọc: bỏ `--scope`, `--tests`.
- `--model` bỏ trống thì lấy mặc định của engine (bảng dưới). Engine claude: thêm `--budget 3` để chặn tiền mỗi job.
- Sửa hoặc hỏi tiếp (rẻ hơn job mới): tên job mới, brief mới, thêm `--conversation <id>` mà script đã in.
- Mã thoát: `0` chạy xong (chưa chắc đúng), `1` hỏng (lần đầu: sửa tiếp, đổi model hoặc chia nhỏ), `2` phanh (mục 4).
- Cho đọc thêm: `--add-dir <thư mục>`. Dừng hoặc hoàn tác: `agy_job.py stop|revert <job> --repo <repo>` (nhiều job thì
  hoàn tác job mới trước).
- Output của script là đủ: không đọc mã script, không mở `.agy/*.json`. Bản nháp ở `.agy/<job>.draft.md`: grep tiêu
  đề, chỉ đọc phần cần.
- Agent không bao giờ đọc `data\`, `runtime\`, `.worktrees\`, `rust\target\`, `.venv\` (engine claude chặn bằng
  quyền; agy chỉ được dặn trong prompt). API key và HF token nằm ở `%LOCALAPPDATA%`, ngoài repo: không `--add-dir`
  vào đó. Không sửa cài đặt trong `~/.gemini` hay `~/.claude`.

| Việc | Engine claude (`--model`) | Engine agy (`--model`, xem `agy models`) |
|---|---|---|
| Plan, lỗi khó, review | `claude-opus-5-5` (mặc định) | `gemini-4-neon-xhigh` (mặc định) |
| Code, test | `claude-sonnet-5-5` (mặc định) | `gemini-4-hydrogen-high` (mặc định) |
| Code Rust `unsafe`/FFI, đồng thời, DSP khó | `claude-opus-5-5` | `gemini-4-hydrogen-xhigh` |
| Tài liệu, đổi chữ, đổi tên, tóm tắt log | `claude-haiku-5-5` | `gemini-4-hydrogen-medium` |

**Brief `code`** (agent không thấy cuộc trò chuyện). Phạm vi, lệnh được chạy, cấm git và báo blockers script đã tự thêm.
```
Mục tiêu:
Đọc trước: <file liên quan, file mẫu để làm theo>
Đã chốt: <chép lại quyết định, interface không được đổi>
Tiêu chí xong: <kiểm được bằng test hoặc diff; test nào phải đỏ khi chưa sửa>
Giới hạn (nếu gọi Google AI hay mạng): <số request, nhịp gọi, khi lỗi; dữ liệu server giả trong test ghi là giả định>
```

**Brief `plan`, `review`**: tiếng Anh, ≤ 250 từ, yêu cầu trả lời tiếng Việt. agy ở chế độ này không liệt kê thư mục
hay grep được, nên ghi đủ đường dẫn (thư mục lớn: `git ls-files > .agy/index.txt` rồi trỏ vào). Engine claude grep
được, nhưng vẫn ghi đường dẫn cho nhanh và rẻ.
```
Task: <việc và đầu ra cần có>
Files: <đường dẫn; không dán nội dung, không đưa kết luận của Claude>
Questions: <đánh số>
```

## 4. Phanh: dừng và báo người dùng

- **Mã thoát 2, agent đổi kiến trúc đã chốt, hoặc quá giờ**: `revert`, báo một dòng.
- **Khó hoàn tác** (push, release, force-push, tag, xoá file hoặc repo, đổi secret hay cài đặt chung): agent không bao
  giờ làm. Claude chỉ làm khi người dùng đồng ý đúng việc đó, và nói rõ có hoàn tác được không.
- **Gọi Google AI bằng key thật, hoặc tải model lớn**: hỏi trước, nêu số request, hạn mức sẽ tốn, rủi ro. Test dùng
  máy khách giả.
- **Quá gấp đôi** số job, số phút hoặc số tiền đã ước lượng: hỏi có làm tiếp không.

## 5. Báo cáo

Ngắn: một dòng khi giao job (việc, engine, model), một dòng khi xong (kết quả, kiểm bằng gì, tốn bao nhiêu). Cuối việc:
model nào viết gì, Claude viết gì và vì sao, đã kiểm gì, chưa kiểm gì.
