# Bản cài đặt Guzz

Đóng gói Guzz (thư mục cha của `installer\`, tức gốc repo) thành **một** file `GuzzSetup-<phiên bản>.exe`. Người dùng bấm hai lần là
xong: không hỏi thư mục, không cần mạng, không cần admin. Chỉ có đúng một trang hỏi — trang
[**Tuỳ chọn**](#trang-tuỳ-chọn), bỏ trống hết rồi bấm Cài đặt cũng xong. Cài xong có shortcut
**Guzz** ở Desktop và Start Menu — click vào icon là chạy.

```
guzz.iss     kịch bản Inno Setup 6 (UTF-8 có BOM — giữ nguyên khi sửa)
build.ps1    đóng gói: đọc phiên bản, tạo ảnh cho trình cài đặt, gọi iscc
assets\      ảnh trình cài đặt, build.ps1 tự tạo từ gui\assets\icon.png
out\         file cài đặt xuất ra
```

## Build

Cần Inno Setup 6 (`iscc.exe`). Chưa có thì:

```powershell
scoop bucket add extras; scoop install inno-setup
```

hoặc `winget install -e --id JRSoftware.InnoSetup`.

Gốc repo phải **đã chạy `install.ps1`** — tức là có `runtime\python` (Python standalone do uv tải) và
`runtime\ffmpeg`, vì file cài đặt mang sẵn cả runtime. `build.ps1` kiểm tra và báo lỗi nếu thiếu.

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoShortcut
powershell -ExecutionPolicy Bypass -File .\installer\build.ps1
```

CI trên GitHub (`.github/workflows/ci.yml`) làm đúng hai bước này trên máy Windows sạch: mỗi lần push lên
`main` hay mở pull request thì chạy test và build thử bản cài đặt (tải về ở mục Artifacts của lượt chạy);
push tag `v*` (ví dụ `v1.2.0`, phải khớp `VERSION`) thì tạo thêm GitHub Release kèm file cài đặt.

| Tuỳ chọn | Ý nghĩa |
|---|---|
| `-NguonApp D:\Guzz` | thư mục app khác (mặc định: gốc repo, thư mục cha của `installer\`) |
| `-ThuMucRa D:\ra` | nơi xuất file (mặc định `out\`) |
| `-PhienBan 1.1.0` | ghi đè phiên bản (mặc định đọc `VERSION` trong `gui\paths.py`) |
| `-Nhanh` | nén `lzma2/fast` để build thử cho nhanh — file to hơn nhiều, **đừng** phát hành |
| `-BoQuaAnh` | không tạo lại ảnh trình cài đặt |

Đổi phiên bản app thì sửa `VERSION` trong `gui\paths.py`, `build.ps1` tự lấy theo.

## Bản cài đặt làm gì

- Cài vào `%LOCALAPPDATA%\Programs\Guzz`. **Per-user, không hiện UAC** — đúng nghĩa bấm phát là cài.
  Chọn chỗ này (không phải `Program Files`) còn vì nút **Cài đặt runtime** ở trang Nhận diện người nói
  chạy `install.ps1 -DiarizationOnly` ghi vào `runtime\nguoi_noi`; nằm trong `Program Files` thì lỗi quyền ghi.
- Shortcut **Guzz** ở Desktop và Start Menu, trỏ tới `runtime\python\pythonw.exe "…\gui\main.py"`,
  thư mục làm việc là thư mục app, icon `gui\assets\icon.ico`.
- Có mục **Guzz** trong Apps & features để gỡ.
- Không đăng ký chạy cùng Windows (app không chạy nền).
- Dữ liệu người dùng vẫn ở `%LOCALAPPDATA%\Guzz` (xem `app_paths.py`): lần đầu mở app tự chép
  `config.default.txt` và các prompt mẫu sang đó.

## Trang Tuỳ chọn

Trang duy nhất có hỏi, và hỏi gì cũng bỏ qua được — để trống hết rồi bấm **Cài đặt** thì bản cài đặt
chạy y như trước. Ba mục:

| Mục | Ghi vào | App đọc ở |
|---|---|---|
| **API key Google AI Studio** | `%LOCALAPPDATA%\Guzz\api_key.txt` | `google_ai.nguon_api_key()` |
| **Token Hugging Face** | `%LOCALAPPDATA%\Guzz\hf_token.txt` | `diarization.token_source()` |
| **Cài luôn runtime nhận diện người nói** | `<thư mục app>\runtime\nguoi_noi` | chạy `install.ps1 -DiarizationOnly` |

- Cả hai ô nhập đều che ký tự; dòng chữ dưới ô cho biết chuỗi vừa dán có giống key Google (`AIza…`,
  39 ký tự) / token Hugging Face (`hf_…`) không. Không giống thì hỏi lại một câu chứ không chặn.
- **Để trống thì không đụng gì**: máy đã có key / token cũ vẫn giữ nguyên (dòng chữ dưới ô nói rõ máy
  đang có key nào, kể cả key ở biến môi trường `GEMINI_API_KEY` hay của GoogleAITranscribe).
- Hai file này nằm trong thư mục dữ liệu nên gỡ app vẫn còn, trừ khi người dùng đồng ý xoá dữ liệu ở
  hộp thoại cuối lúc gỡ.
- Đánh dấu mục runtime thì ngay sau khi chép file, bản cài đặt gọi `install.ps1 -DiarizationOnly` trong
  một cửa sổ PowerShell (tải 3–5 GB, cần mạng, vài chục phút) và chờ xong mới sang trang báo kết thúc.
  Lỗi hay đóng cửa sổ giữa chừng thì chỉ báo một câu rồi vẫn cài xong — Guzz gõ chữ bình thường, cài
  lại runtime sau trong app.
- Hai nút **Lấy API key** / **Tạo token** và **Điều khoản model** mở trang web tương ứng bằng trình
  duyệt mặc định.

### Đóng gói cái gì

Toàn bộ thư mục app **trừ**: `data\` (dữ liệu của máy đang phát triển), `portable` (có file này thì app
ghi dữ liệu cạnh code — bản cài đặt không được có), `tests\`, `.git\`, `runtime\nguoi_noi\`,
`runtime\_tai_ve\`, `runtime\python\Scripts\` (chỉ là wrapper `pip.exe`, `pyside6-*.exe`… nhúng sẵn
đường dẫn của máy build, app không dùng), và `__pycache__` của code app.

`__pycache__` trong `site-packages` thì **giữ** (~52 MB) cho lần mở app đầu tiên đỡ phải biên dịch lại.

### Nhận diện người nói

`runtime\nguoi_noi` (torch + pyannote, ~4.7 GB) **không** nằm trong file cài đặt — tải về lúc cần. Hai
đường: đánh dấu mục thứ ba ở [trang Tuỳ chọn](#trang-tuỳ-chọn) ngay khi cài, hoặc mở app → trang
**Nhận diện người nói** → **Cài đặt runtime**. Cả hai đều gọi `install.ps1 -DiarizationOnly`.

Muốn máy không có mạng dùng được ngay thì chép `data\hf` sang `runtime\hf` **trước khi build** — app tự
dùng `runtime\hf` nếu có (`app_paths.default_hf_dir`).

## Những điều cần biết

- **SmartScreen**: file cài đặt chưa ký số nên lần đầu Windows có thể hiện "Windows protected your PC".
  Bấm *More info* → *Run anyway*. Muốn hết hẳn thì phải mua chứng chỉ ký code (EV càng nhanh có uy tín).
- **Cài đè bản mới**: chạy file cài đặt mới là xong, giữ nguyên thư mục cũ và dữ liệu. App đang chạy thì
  trình cài đặt hỏi để tự đóng (dùng Restart Manager, không ép tắt giữa chừng, tránh mất việc đang chuyển
  đổi dở). Cài xong không tự mở lại.
- **Gỡ**: xoá thư mục app kể cả `runtime\nguoi_noi`, rồi hỏi có xoá luôn dữ liệu
  (`%LOCALAPPDATA%\Guzz`: config, API key, nhật ký, model đã tải) không — mặc định là **không**, để cài
  lại vẫn còn. Gỡ im lặng (`/VERYSILENT`) thì không hỏi và luôn giữ dữ liệu.
- **Máy đích**: Windows 10 trở lên, 64-bit. Python embeddable cần Universal CRT — Windows 10 có sẵn.
- **Cài im lặng** (để triển khai hàng loạt):
  `GuzzSetup-1.0.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`
  Cài im lặng không hiện trang Tuỳ chọn, nhưng đặt được cả ba mục bằng tham số:

  | Tham số | Ý nghĩa |
  |---|---|
  | `/APIKEY=AIza...` | ghi API key Google vào `%LOCALAPPDATA%\Guzz\api_key.txt` |
  | `/HFTOKEN=hf_...` | ghi token Hugging Face vào `%LOCALAPPDATA%\Guzz\hf_token.txt` |
  | `/NGUOINOI=1` | cài luôn runtime nhận diện người nói (tải 3–5 GB, cần mạng) |

  Không đưa tham số nào thì mục đó bỏ qua, key / token cũ trên máy giữ nguyên. Tham số cũng dùng được
  khi cài bình thường: giá trị được điền sẵn vào trang Tuỳ chọn.
- Trên máy đang phát triển, chạy file cài đặt sẽ **đè** shortcut `Guzz` ở Desktop / Start Menu mà
  `install.ps1` tạo ra (cùng tên), khiến chúng trỏ sang bản đã cài chứ không phải `C:\Guzz` nữa.
