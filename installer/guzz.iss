; ============================================================================
;  guzz.iss  -  ban cai dat Guzz (Inno Setup 6)
;
;  Mot file GuzzSetup-<phien ban>.exe, bam phat la cai xong: khong hoi thu muc,
;  khong can mang. Runtime (Python embeddable + thu vien + ffmpeg) nam san trong
;  file cai, nen may dich KHONG can Python hay pip.
;
;  Chi co MOT trang hoi: trang "Tuy chon" (xem [Code]) - de trong het roi bam
;  Cai dat cung duoc. Tren do co the:
;      - dan API key Google  -> %LOCALAPPDATA%\Guzz\api_key.txt
;      - dan token Hugging Face -> %LOCALAPPDATA%\Guzz\hf_token.txt
;      - danh dau cai luon runtime nhan dien nguoi noi (install.ps1 -DiarizationOnly,
;        tai 3-5 GB, can mang) ngay trong luc cai.
;  Cai im lang thi dat qua tham so: /APIKEY=... /HFTOKEN=... /NGUOINOI=1
;
;  Cai vao %LOCALAPPDATA%\Programs\Guzz, KHONG can quyen admin (khong hien UAC):
;  nho vay nut "Cai dat runtime" o trang Nhan dien nguoi noi van ghi duoc vao
;  runtime\nguoi_noi (install.ps1 -DiarizationOnly).
;
;  Du lieu nguoi dung van nam o %LOCALAPPDATA%\Guzz (xem app_paths.py), gu bo
;  app khong dong vao, tru khi nguoi dung dong y o hop thoai cuoi.
;
;  Build: .\build.ps1   (hoac: iscc /DNguonApp=C:\Guzz /DPhienBan=1.0.0 guzz.iss)
;
;  Tep nay phai luu dang UTF-8 CO BOM thi tieng Viet co dau moi dung.
; ============================================================================

#define TenApp      "Guzz"
#define NhaPhatHanh "Guzz"

#ifndef PhienBan
  #define PhienBan "1.0.0"
#endif
#ifndef NguonApp
  #define NguonApp "C:\Guzz"
#endif
#ifndef ThuMucRa
  #define ThuMucRa "out"
#endif
; build.ps1 -Nhanh dat "lzma2/fast" de build thu cho nhanh (file to hon nhieu).
#ifndef Nen
  #define Nen "lzma2/max"
#endif

; Duong dan trong shortcut / [Run]; Inno tu doi {app} luc cai.
#define Pythonw "{app}\runtime\python\pythonw.exe"
#define MainPy  "{app}\gui\main.py"

; Chan ngay luc build neu thu muc nguon thieu code hoac chua chay install.ps1.
#if !FileExists(AddBackslash(NguonApp) + "gui\main.py")
  #error Khong thay gui\main.py trong NguonApp - sai duong dan thu muc app?
#endif
#if !FileExists(AddBackslash(NguonApp) + "runtime\python\pythonw.exe")
  #error Thieu runtime\python - chay "powershell -ExecutionPolicy Bypass -File install.ps1" trong thu muc app truoc.
#endif
#if !FileExists(AddBackslash(NguonApp) + "runtime\ffmpeg\ffmpeg.exe")
  #error Thieu runtime\ffmpeg\ffmpeg.exe - chay install.ps1 trong thu muc app truoc.
#endif

[Setup]
; AppId co dinh: doi gia tri nay thi ban cu se khong duoc nhan ra la cung mot app.
AppId={{6A2F9C71-3B84-4D5E-9A17-2C8E5F0D7B43}
AppName={#TenApp}
AppVersion={#PhienBan}
AppVerName={#TenApp} {#PhienBan}
AppPublisher={#NhaPhatHanh}
VersionInfoVersion={#PhienBan}
VersionInfoCompany={#NhaPhatHanh}
VersionInfoDescription=Ban cai dat {#TenApp}
VersionInfoProductName={#TenApp}

; Per-user: khong can admin, khong hien UAC.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
DefaultDirName={localappdata}\Programs\{#TenApp}
UsePreviousAppDir=yes
DirExistsWarning=no

; Guzz can Windows 10 64-bit tro len (Python embeddable can Universal CRT).
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; Bo trang chao, trang chon thu muc, trang chon nhom Start Menu, trang xac nhan.
; Chi con trang "Tuy chon" ([Code], bo qua duoc), thanh tien do roi trang bao xong.
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
WizardStyle=modern
; WizardStyle=modern mac dinh la 120,120. Trang Tuy chon dai (ba muc, moi muc
; kem doan chu goi y hai dong) nen noi chieu cao len 140: do cao thua ra de danh
; cho may dat co chu to hon, chu xuong them dong cung khong bi cat.
WizardSizePercent=120,140
ShowLanguageDialog=no
SetupMutex=GuzzSetupMutex

; App dang chay thi dung Restart Manager de dong (khong ep tat de khoi mat
; viec dang chuyen doi do), cai xong khong tu mo lai - nguoi dung tu bam icon.
CloseApplications=yes
RestartApplications=no

OutputDir={#ThuMucRa}
OutputBaseFilename=GuzzSetup-{#PhienBan}
Compression={#Nen}
SolidCompression=yes
; Nhieu luong cho do lau; de 1 thi nen nho hon vai phan tram nhung build rat cham.
LZMANumBlockThreads=4
SetupIconFile={#NguonApp}\gui\assets\icon.ico
UninstallDisplayName={#TenApp}
UninstallDisplayIcon={app}\gui\assets\icon.ico

; build.ps1 tao cac anh nay tu gui\assets\icon.png; khong co thi dung anh mac dinh cua Inno.
#if FileExists(SourcePath + "assets\wizard-large.bmp")
WizardImageFile=assets\wizard-large.bmp,assets\wizard-large-125.bmp,assets\wizard-large-150.bmp,assets\wizard-large-200.bmp
WizardSmallImageFile=assets\wizard-small.bmp,assets\wizard-small-125.bmp,assets\wizard-small-150.bmp,assets\wizard-small-200.bmp
#endif

[Languages]
Name: "vi"; MessagesFile: "compiler:Default.isl"

[Files]
; Ca thu muc app, tru: du lieu nguoi dung (data), file "portable" (co no thi app
; ghi du lieu canh code - ban cai dat khong duoc co), tests, bytecode cua app,
; runtime\nguoi_noi (vai GB, cai sau tu trong app) va rac cua install.ps1.
; Giu lai __pycache__ cua site-packages (~52 MB) cho lan mo app dau tien do nhanh.
Source: "{#NguonApp}\*"; DestDir: "{app}"; \
    Excludes: "\data,\portable,\tests,\.git,\.gitignore,\.github,\.claude,\.agy,\.venv,\.worktrees,\installer,\rust,\.fast,\bench_core.py,\Guzz_Rust.cmd,\.python-version,\REFACTOR_PLAN.md,\runtime\nguoi_noi,\runtime\_tai_ve,\runtime\python\Scripts,\__pycache__,\gui\__pycache__,\gui\pages\__pycache__,*.pyo"; \
    Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; Ban cu de lai bytecode cu thi xoa, tranh app nap nham module da bo.
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\gui\__pycache__"
Type: filesandordirs; Name: "{app}\gui\pages\__pycache__"

[Icons]
; Tro thang vao pythonw.exe cua runtime, thu muc lam viec la thu muc app.
Name: "{autoprograms}\{#TenApp}"; Filename: "{#Pythonw}"; Parameters: """{#MainPy}"""; \
    WorkingDir: "{app}"; IconFilename: "{app}\gui\assets\icon.ico"; Comment: "{cm:MoTaApp}"
Name: "{autodesktop}\{#TenApp}"; Filename: "{#Pythonw}"; Parameters: """{#MainPy}"""; \
    WorkingDir: "{app}"; IconFilename: "{app}\gui\assets\icon.ico"; Comment: "{cm:MoTaApp}"

[Run]
Filename: "{#Pythonw}"; Parameters: """{#MainPy}"""; WorkingDir: "{app}"; \
    Description: "{cm:MoApp}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; runtime\nguoi_noi va bytecode sinh ra sau khi cai, Inno khong tu biet.
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\gui\__pycache__"
Type: filesandordirs; Name: "{app}\gui\pages\__pycache__"
Type: dirifempty; Name: "{app}"

[CustomMessages]
MoTaApp=Guzz - chuyển âm thanh thành văn bản bằng Google AI Studio
MoApp=Mở Guzz ngay
HoiXoaDuLieu=Xoá luôn dữ liệu của Guzz (cấu hình, API key, nhật ký, model đã tải)?%n%nChọn Không nếu bạn định cài lại.%n%n%1

; --- trang Tuy chon (dung trong [Code]) ---
TuyChonTieuDe=Tuỳ chọn
TuyChonMoTa=Cả ba mục dưới đây đều bỏ qua được — bấm Cài đặt luôn cũng xong.

TuyChonKeyMuc=API key Google AI Studio
TuyChonKeyGoiY=Không có key thì app không gõ chữ được. Key lưu riêng trong hồ sơ Windows của bạn, không nằm trong config, cài lại vẫn còn.
TuyChonKeyNut=Lấy API key
TuyChonKeyChuaCo=Máy chưa có key. Bỏ trống thì nhập sau trong app, trang Google AI Studio.
TuyChonKeyDaCo=Máy đã có key %1 — bỏ trống thì giữ nguyên key đó.
TuyChonKeyGAIT=Máy có key của GoogleAITranscribe, app dùng lại key đó nếu bạn bỏ trống.
TuyChonKeyBien=Máy đang có key ở biến môi trường %1; key nhập ở đây được dùng trước.
TuyChonKeyLa=Key Google thường bắt đầu bằng AIza và dài 39 ký tự — xem lại chỗ dán.
TuyChonKeyOk=Sẽ lưu vào %1
TuyChonKeyHoiTiep=Key vừa nhập không giống key của Google AI Studio (thường bắt đầu bằng AIza, dài 39 ký tự).%n%nVẫn lưu key này?

TuyChonTokenMuc=Token Hugging Face
TuyChonTokenGoiY=Chỉ cần khi nhận diện người nói bằng pyannote: token loại Read, và phải bấm đồng ý điều khoản trên trang model thì mới tải được model.
TuyChonTokenNut=Tạo token
TuyChonTokenNutDieuKhoan=Điều khoản model
TuyChonTokenChuaCo=Máy chưa có token. Bỏ trống thì nhập sau trong app, trang Nhận diện người nói.
TuyChonTokenDaCo=Máy đã có token %1 — bỏ trống thì giữ nguyên token đó.
TuyChonTokenHeThong=Máy đã có token của "hf auth login", app dùng lại token đó nếu bạn bỏ trống.
TuyChonTokenBien=Máy đang có token ở biến môi trường HF_TOKEN; token nhập ở đây được dùng trước.
TuyChonTokenLa=Token Hugging Face thường bắt đầu bằng hf_ — xem lại chỗ dán.
TuyChonTokenOk=Sẽ lưu vào %1
TuyChonTokenHoiTiep=Token vừa nhập không giống token Hugging Face (thường bắt đầu bằng hf_).%n%nVẫn lưu token này?

TuyChonRuntime=Cài luôn runtime nhận diện người nói (torch + pyannote)
TuyChonRuntimeGoiY=Tải 3-5 GB, cần mạng, mất vài chục phút; máy không có GPU NVIDIA thì tự cài bản CPU. Bỏ qua cũng được: trong app có nút Cài đặt runtime.
TuyChonRuntimeDaCo=Bản cài trước đã có runtime này rồi; chỉ đánh dấu nếu muốn cài lại cho đủ.

CaiRuntimeTieuDe=Runtime nhận diện người nói
CaiRuntimeMoTa=Cửa sổ PowerShell đang tải Python, torch và pyannote.audio về thư mục app.
CaiRuntimeDangChay=Đang tải và cài (3-5 GB) — có thể mất vài chục phút, đừng tắt máy.
CaiRuntimeThieuScript=Không thấy %1 nên bỏ qua bước cài runtime nhận diện người nói.
CaiRuntimeLoi=Chưa cài xong runtime nhận diện người nói (mã %1).%n%nGuzz vẫn gõ chữ bình thường. Cài lại lúc nào cũng được: mở app, trang Nhận diện người nói, nút Cài đặt runtime.
LuuLoi=Không ghi được %1

[Messages]
; Inno 6 chua co ban dich tieng Viet, nen dich tay nhung cau thuc su hien ra.
; Cau nao khong co o day thi rot ve tieng Anh cua Default.isl.
SetupAppTitle=Cài đặt
SetupWindowTitle=Cài đặt %1
UninstallAppTitle=Gỡ cài đặt
UninstallAppFullTitle=Gỡ %1

ButtonBack=< &Quay lại
ButtonNext=&Tiếp >
ButtonInstall=&Cài đặt
ButtonOK=OK
ButtonCancel=Huỷ
ButtonYes=&Có
ButtonYesToAll=Có với &tất cả
ButtonNo=&Không
ButtonNoToAll=Khô&ng với tất cả
ButtonFinish=&Xong
ButtonBrowse=&Chọn...
ButtonWizardBrowse=C&họn...
ButtonNewFolder=&Tạo thư mục mới

InformationTitle=Thông tin
ConfirmTitle=Xác nhận
ErrorTitle=Lỗi
ExitSetupTitle=Thoát cài đặt
ExitSetupMessage=Chưa cài xong. Thoát bây giờ thì Guzz sẽ không được cài.%n%nBạn có thể chạy lại bản cài đặt này sau.%n%nThoát?

WizardPreparing=Chuẩn bị cài
PreparingDesc=Đang chuẩn bị cài [name] vào máy.
PreviousInstallNotCompleted=Lần cài hoặc gỡ [name] trước chưa xong. Hãy khởi động lại máy rồi chạy lại bản cài đặt này.
CannotContinue=Không cài tiếp được. Bấm Huỷ để thoát.
ApplicationsFound=Các ứng dụng sau đang giữ tệp mà bản cài đặt cần cập nhật. Nên để bản cài đặt tự đóng chúng.
ApplicationsFound2=Các ứng dụng sau đang giữ tệp mà bản cài đặt cần cập nhật. Nên để bản cài đặt tự đóng chúng.
CloseApplications=&Tự đóng các ứng dụng đó
DontCloseApplications=&Không đóng
StatusClosingApplications=Đang đóng ứng dụng...
StatusRestartingApplications=Đang mở lại ứng dụng...

WizardInstalling=Đang cài
InstallingLabel=Đang cài [name] vào máy, chờ một lát.
StatusCreateDirs=Đang tạo thư mục...
StatusExtractFiles=Đang giải nén tệp...
StatusCreateIcons=Đang tạo shortcut...
StatusSavingUninstall=Đang lưu thông tin gỡ cài đặt...
StatusRunProgram=Đang hoàn tất...
StatusRollback=Đang hoàn tác các thay đổi...

FinishedHeadingLabel=Đã cài xong [name]
FinishedLabelNoIcons=Đã cài [name] vào máy.
FinishedLabel=Đã cài [name] vào máy. Mở app bằng shortcut Guzz ở Desktop hoặc Start Menu.
ClickFinish=Bấm Xong để đóng bản cài đặt.

; Loi hay gap
WinVersionTooLowError=Guzz cần %1 phiên bản %2 trở lên.
WindowsVersionNotSupported=Bản cài đặt này không chạy được trên phiên bản Windows của máy.
OnlyOnTheseArchitectures=Guzz chỉ cài được trên Windows 64-bit.
SetupAppRunningError=Bản cài đặt thấy %1 đang chạy.%n%nHãy đóng app rồi bấm OK để cài tiếp, hoặc Huỷ để thoát.
UninstallAppRunningError=Bản gỡ cài đặt thấy %1 đang chạy.%n%nHãy đóng app rồi bấm OK để gỡ tiếp, hoặc Huỷ để thoát.
DiskSpaceWarningTitle=Không đủ chỗ trống
DiskSpaceWarning=Bản cài đặt cần ít nhất %1 KB chỗ trống, ổ đĩa chỉ còn %2 KB.%n%nVẫn cài tiếp?
ErrorTooManyFilesInDir=Không ghi được tệp vào thư mục "%1" vì thư mục có quá nhiều tệp.

; Go cai dat
ConfirmUninstall=Gỡ %1 và toàn bộ thành phần của nó khỏi máy?
OnlyAdminCanUninstall=Chỉ tài khoản quản trị mới gỡ được bản cài đặt này.
UninstallStatusLabel=Đang gỡ %1 khỏi máy, chờ một lát.
StatusUninstalling=Đang gỡ %1...
UninstalledAll=Đã gỡ %1 khỏi máy.
UninstalledMost=Đã gỡ %1.%n%nCòn vài thứ không xoá được, bạn có thể xoá tay.
UninstallNotFound=Không thấy tệp "%1", không gỡ được.
UninstallOpenError=Không mở được tệp "%1", không gỡ được.

[Code]
{ ===========================================================================
  Trang "Tuy chon": trang duy nhat co hoi, va hoi gi cung bo qua duoc.
    1. API key Google   -> %LOCALAPPDATA%\Guzz\api_key.txt   (google_ai.py doc)
    2. Token Hugging Face -> %LOCALAPPDATA%\Guzz\hf_token.txt (diarization.py doc)
    3. Cai luon runtime nhan dien nguoi noi: chay install.ps1 -DiarizationOnly
       ngay sau khi chep file, dung dung script ma nut trong app goi.
  Hai file tren nam trong thu muc du lieu nen go app van giu (tru khi nguoi dung
  dong y xoa o hop thoai cuoi), va KHONG bao gio ghi de gia tri cu bang chuoi rong.

  Cai im lang: /APIKEY=... /HFTOKEN=... /NGUOINOI=1  (InitializeWizard van chay
  khi /VERYSILENT nen cac o nhap duoc dien san tu tham so). }

const
  URL_KEY_GOOGLE = 'https://aistudio.google.com/apikey';
  URL_TOKEN_HF = 'https://huggingface.co/settings/tokens';
  URL_MODEL_HF = 'https://huggingface.co/pyannote/speaker-diarization-community-1';

var
  TrangTuyChon: TWizardPage;
  ONhapKey, ONhapToken: TPasswordEdit;
  NhanKey, NhanToken: TNewStaticText;
  ChonRuntimeNguoiNoi: TNewCheckBox;
  NhanRuntimeDaCo: TNewStaticText;
  TrangCaiRuntime: TOutputProgressWizardPage;
  ConTro: Integer;   { day trang hien tai khi dung bo cuc o duoi }

function ThuMucGuzz: String;
begin
  Result := ExpandConstant('{localappdata}\Guzz');
end;

function FileApiKey: String;
begin
  Result := ThuMucGuzz + '\api_key.txt';
end;

function FileTokenHF: String;
begin
  Result := ThuMucGuzz + '\hf_token.txt';
end;

{ Doc ca file, cat khoang trang hai dau; khong co file thi tra ve chuoi rong. }
function DocChuoi(duongDan: String): String;
var
  thoAnsi: AnsiString;
  tho: String;
begin
  Result := '';
  if not FileExists(duongDan) then
    Exit;
  if LoadStringFromFile(duongDan, thoAnsi) then
  begin
    tho := thoAnsi;
    Result := Trim(tho);
  end;
end;

{ AIza…9xYz - du de nguoi dung nhan ra key cu ma khong hien ca key. }
function CheBot(s: String): String;
begin
  if Length(s) > 10 then
    Result := Copy(s, 1, 4) + '…' + Copy(s, Length(s) - 3, 4)
  else
    Result := '…';
end;

{ Tham so dong lenh dang co/khong: /NGUOINOI, /NGUOINOI=1, /NGUOINOI=yes deu la co. }
function ThamSoBat(ten: String): Boolean;
var
  v: String;
begin
  v := Lowercase(Trim(ExpandConstant('{param:' + ten + '|0}')));
  Result := (v = '') or (v = '1') or (v = 'yes') or (v = 'true') or (v = 'co');
end;

function KeyGoogleHopLe(key: String): Boolean;
begin
  Result := (Copy(key, 1, 4) = 'AIza') and (Length(key) >= 35);
end;

function TokenHFHopLe(token: String): Boolean;
begin
  Result := Copy(token, 1, 3) = 'hf_';
end;

{ Dong chu duoi o nhap: dang go thi soi chinh chuoi vua dan, de trong thi noi
  may dang co san key/token nao (theo dung thu tu ma app tim). }
procedure CapNhatNhanKey;
var
  key: String;
begin
  key := Trim(ONhapKey.Text);
  if key <> '' then
  begin
    if KeyGoogleHopLe(key) then
      NhanKey.Caption := FmtMessage(CustomMessage('TuyChonKeyOk'), [FileApiKey])
    else
      NhanKey.Caption := CustomMessage('TuyChonKeyLa');
    Exit;
  end;
  key := DocChuoi(FileApiKey);
  if key <> '' then
    NhanKey.Caption := FmtMessage(CustomMessage('TuyChonKeyDaCo'), [CheBot(key)])
  else if Trim(GetEnv('GEMINI_API_KEY')) <> '' then
    NhanKey.Caption := FmtMessage(CustomMessage('TuyChonKeyBien'), ['GEMINI_API_KEY'])
  else if Trim(GetEnv('GOOGLE_API_KEY')) <> '' then
    NhanKey.Caption := FmtMessage(CustomMessage('TuyChonKeyBien'), ['GOOGLE_API_KEY'])
  else if DocChuoi(ExpandConstant('{localappdata}\GoogleAITranscribe\api_key.txt')) <> '' then
    NhanKey.Caption := CustomMessage('TuyChonKeyGAIT')
  else
    NhanKey.Caption := CustomMessage('TuyChonKeyChuaCo');
end;

procedure CapNhatNhanToken;
var
  token: String;
begin
  token := Trim(ONhapToken.Text);
  if token <> '' then
  begin
    if TokenHFHopLe(token) then
      NhanToken.Caption := FmtMessage(CustomMessage('TuyChonTokenOk'), [FileTokenHF])
    else
      NhanToken.Caption := CustomMessage('TuyChonTokenLa');
    Exit;
  end;
  token := DocChuoi(FileTokenHF);
  if token <> '' then
    NhanToken.Caption := FmtMessage(CustomMessage('TuyChonTokenDaCo'), [CheBot(token)])
  else if Trim(GetEnv('HF_TOKEN')) <> '' then
    NhanToken.Caption := CustomMessage('TuyChonTokenBien')
  else if DocChuoi((GetEnv('USERPROFILE') + '\.cache\huggingface\token')) <> '' then
    NhanToken.Caption := CustomMessage('TuyChonTokenHeThong')
  else
    NhanToken.Caption := CustomMessage('TuyChonTokenChuaCo');
end;

procedure KeyDaDoi(Sender: TObject);
begin
  CapNhatNhanKey;
end;

procedure TokenDaDoi(Sender: TObject);
begin
  CapNhatNhanToken;
end;

procedure MoTrang(url: String);
var
  ma: Integer;
begin
  ShellExec('open', url, '', '', SW_SHOWNORMAL, ewNoWait, ma);
end;

procedure BamLayKey(Sender: TObject);
begin
  MoTrang(URL_KEY_GOOGLE);
end;

procedure BamTaoToken(Sender: TObject);
begin
  MoTrang(URL_TOKEN_HF);
end;

procedure BamDieuKhoanModel(Sender: TObject);
begin
  MoTrang(URL_MODEL_HF);
end;

{ ==== Bo cuc trang Tuy chon ====
  Con tro doc chay tu tren xuong, moi thu tu khai chieu cao that roi day con tro
  xuong. Truoc kia dat cung toa do voi 13px mot dong chu: chu hai dong bi cat mat
  dong duoi va o nhap de len, vi chieu cao dong that con tuy font va do phong to
  cua man hinh (may 125% tro len la lech). Don vi truyen vao la don vi chua phong
  to, ScaleX/ScaleY lo phan DPI. }

function LonHon(a, b: Integer): Integer;
begin
  if a > b then Result := a else Result := b;
end;

procedure Cach(donVi: Integer);
begin
  ConTro := ConTro + ScaleY(donVi);
end;

{ rong = 0: rong bang ca trang. Nhan tu xuong dong, AdjustHeight cho dung so dong. }
function TaoNhan(rong: Integer; chu: String; dam: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(TrangTuyChon);
  Result.Parent := TrangTuyChon.Surface;
  Result.Left := 0;
  Result.Top := ConTro;
  if rong > 0 then
    Result.Width := rong
  else
    Result.Width := TrangTuyChon.SurfaceWidth;
  Result.AutoSize := False;
  Result.WordWrap := True;
  if dam then
    Result.Font.Style := [fsBold];
  Result.Caption := chu;
  Result.AdjustHeight;
  ConTro := Result.Top + Result.Height;
end;

{ Nhan trang thai duoi o nhap: luc tao chua co chu (CapNhatNhan* dien sau) nen
  chua san hai dong - cau "May da co key ..." co the dai hon mot dong. }
function TaoNhanTrangThai: TNewStaticText;
begin
  Result := TaoNhan(0, 'X', False);
  Result.Height := Result.Height * 2;
  Result.Caption := '';
  ConTro := Result.Top + Result.Height;
end;

{ Nut o ben phai, 'tren' tinh san de can giua theo dong tieu de ben trai. }
function TaoNut(rong, cachPhai, tren: Integer; chu: String): TNewButton;
begin
  Result := TNewButton.Create(TrangTuyChon);
  Result.Parent := TrangTuyChon.Surface;
  Result.Width := ScaleX(rong);
  Result.Height := ScaleY(21);
  Result.Left := TrangTuyChon.SurfaceWidth - ScaleX(rong + cachPhai);
  Result.Top := tren;
  Result.Caption := chu;
end;

function TaoONhap: TPasswordEdit;
begin
  Result := TPasswordEdit.Create(TrangTuyChon);
  Result.Parent := TrangTuyChon.Surface;
  Result.Left := 0;
  Result.Top := ConTro;
  Result.Width := TrangTuyChon.SurfaceWidth;
  Result.Height := ScaleY(21);
  ConTro := Result.Top + Result.Height;
end;

{ Tieu de muc (chu dam) + nut ben phai tren cung mot hang; tra ve day cua hang. }
function TaoTieuDeMuc(chu: String; chuaNut: Integer): Integer;
var
  nhan: TNewStaticText;
begin
  nhan := TaoNhan(TrangTuyChon.SurfaceWidth - ScaleX(chuaNut), chu, True);
  { Nut cao 21, chu cao mot dong: keo nut len cho hai thu can giua nhau. }
  Result := nhan.Top - (ScaleY(21) - nhan.Height) div 2;
end;

procedure InitializeWizard;
var
  nut: TNewButton;
  hangNut: Integer;
begin
  TrangTuyChon := CreateCustomPage(wpWelcome, CustomMessage('TuyChonTieuDe'),
                                   CustomMessage('TuyChonMoTa'));
  ConTro := ScaleY(4);

  { --- 1. API key Google --- }
  hangNut := TaoTieuDeMuc(CustomMessage('TuyChonKeyMuc'), 104);
  nut := TaoNut(96, 0, hangNut, CustomMessage('TuyChonKeyNut'));
  nut.OnClick := @BamLayKey;
  ConTro := LonHon(ConTro, nut.Top + nut.Height);
  Cach(5);
  TaoNhan(0, CustomMessage('TuyChonKeyGoiY'), False);
  Cach(3);
  ONhapKey := TaoONhap;
  ONhapKey.OnChange := @KeyDaDoi;
  Cach(3);
  NhanKey := TaoNhanTrangThai;

  { --- 2. Token Hugging Face --- }
  Cach(10);
  hangNut := TaoTieuDeMuc(CustomMessage('TuyChonTokenMuc'), 210);
  nut := TaoNut(86, 116, hangNut, CustomMessage('TuyChonTokenNut'));
  nut.OnClick := @BamTaoToken;
  nut := TaoNut(110, 0, hangNut, CustomMessage('TuyChonTokenNutDieuKhoan'));
  nut.OnClick := @BamDieuKhoanModel;
  ConTro := LonHon(ConTro, nut.Top + nut.Height);
  Cach(5);
  TaoNhan(0, CustomMessage('TuyChonTokenGoiY'), False);
  Cach(3);
  ONhapToken := TaoONhap;
  ONhapToken.OnChange := @TokenDaDoi;
  Cach(3);
  NhanToken := TaoNhanTrangThai;

  { --- 3. Runtime nhan dien nguoi noi --- }
  Cach(10);
  ChonRuntimeNguoiNoi := TNewCheckBox.Create(TrangTuyChon);
  ChonRuntimeNguoiNoi.Parent := TrangTuyChon.Surface;
  ChonRuntimeNguoiNoi.Left := 0;
  ChonRuntimeNguoiNoi.Top := ConTro;
  ChonRuntimeNguoiNoi.Width := TrangTuyChon.SurfaceWidth;
  ChonRuntimeNguoiNoi.Height := ScaleY(17);
  ChonRuntimeNguoiNoi.Caption := CustomMessage('TuyChonRuntime');
  ConTro := ChonRuntimeNguoiNoi.Top + ChonRuntimeNguoiNoi.Height;
  Cach(3);
  TaoNhan(0, CustomMessage('TuyChonRuntimeGoiY'), False);
  Cach(2);
  { Cau "ban cu da co runtime" chi biet duoc khi da ro thu muc cai - xem
    CurPageChanged; la thu cuoi trang nen cao them mot dong cung khong sao. }
  NhanRuntimeDaCo := TaoNhan(0, 'X', False);
  NhanRuntimeDaCo.Caption := '';

  { Dien san tu tham so dong lenh (cai im lang khong hien trang nay). }
  ONhapKey.Text := Trim(ExpandConstant('{param:APIKEY|}'));
  ONhapToken.Text := Trim(ExpandConstant('{param:HFTOKEN|}'));
  ChonRuntimeNguoiNoi.Checked := ThamSoBat('NGUOINOI');
  CapNhatNhanKey;
  CapNhatNhanToken;

  TrangCaiRuntime := CreateOutputProgressPage(CustomMessage('CaiRuntimeTieuDe'),
                                              CustomMessage('CaiRuntimeMoTa'));
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID <> TrangTuyChon.ID then
    Exit;
  { WizardDirValue chu khong phai hang so app: luc nay app chua chac mo rong duoc. }
  if FileExists(AddBackslash(WizardDirValue) + 'runtime\nguoi_noi\python.exe') then
    NhanRuntimeDaCo.Caption := CustomMessage('TuyChonRuntimeDaCo')
  else
    NhanRuntimeDaCo.Caption := '';
  { Cau nay dai, man hinh hep thi xuong hai dong - cho no tu cao them. }
  NhanRuntimeDaCo.AdjustHeight;
end;

{ Chuoi la thi hoi lai mot cau, nhung van cho di tiep neu nguoi dung chac chan. }
function NextButtonClick(CurPageID: Integer): Boolean;
var
  key, token: String;
begin
  Result := True;
  if CurPageID <> TrangTuyChon.ID then
    Exit;
  key := Trim(ONhapKey.Text);
  if (key <> '') and not KeyGoogleHopLe(key) then
    Result := MsgBox(CustomMessage('TuyChonKeyHoiTiep'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if not Result then
    Exit;
  token := Trim(ONhapToken.Text);
  if (token <> '') and not TokenHFHopLe(token) then
    Result := MsgBox(CustomMessage('TuyChonTokenHoiTiep'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

procedure LuuChuoi(duongDan, noiDung: String);
begin
  ForceDirectories(ExtractFileDir(duongDan));
  { Key va token chi co ky tu ASCII nen SaveStringToFile ghi dung, khong kem BOM
    (Python doc bang utf-8 roi .strip(), co BOM la key hong). }
  if not SaveStringToFile(duongDan, noiDung, False) then
    if not WizardSilent then
      MsgBox(FmtMessage(CustomMessage('LuuLoi'), [duongDan]), mbError, MB_OK);
end;

procedure CaiRuntimeNguoiNoi;
var
  script: String;
  ma, kieuCuaSo: Integer;
  chay: Boolean;
begin
  script := ExpandConstant('{app}\install.ps1');
  if not FileExists(script) then
  begin
    if not WizardSilent then
      MsgBox(FmtMessage(CustomMessage('CaiRuntimeThieuScript'), [script]), mbError, MB_OK);
    Exit;
  end;
  { Cua so PowerShell de hien nen: tai vai GB, nguoi dung can thay no dang chay.
    Cai im lang thi giau di cho dung nghia im lang. }
  if WizardSilent then
    kieuCuaSo := SW_HIDE
  else
  begin
    kieuCuaSo := SW_SHOWNORMAL;
    TrangCaiRuntime.SetText(CustomMessage('CaiRuntimeDangChay'), '');
    TrangCaiRuntime.ProgressBar.Style := npbstMarquee;
    TrangCaiRuntime.Show;
  end;
  try
    chay := Exec('powershell.exe',
                 '-NoProfile -ExecutionPolicy Bypass -File "' + script + '" -DiarizationOnly',
                 ExpandConstant('{app}'), kieuCuaSo, ewWaitUntilTerminated, ma);
  finally
    if not WizardSilent then
      TrangCaiRuntime.Hide;
  end;
  if not chay then
    ma := -1;
  Log('install.ps1 -DiarizationOnly tra ve ma ' + IntToStr(ma));
  if (ma <> 0) and not WizardSilent then
    MsgBox(FmtMessage(CustomMessage('CaiRuntimeLoi'), [IntToStr(ma)]), mbInformation, MB_OK);
end;

{ Chep file xong moi ghi key/token va goi install.ps1 trong thu muc vua cai. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  key, token: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  key := Trim(ONhapKey.Text);
  if key <> '' then
    LuuChuoi(FileApiKey, key);
  token := Trim(ONhapToken.Text);
  if token <> '' then
    LuuChuoi(FileTokenHF, token);
  if ChonRuntimeNguoiNoi.Checked then
    CaiRuntimeNguoiNoi;
end;

{ Go app xong thi hoi co xoa du lieu (%LOCALAPPDATA%\Guzz) khong. Mac dinh la
  KHONG, de nguoi dung cai lai van con config, API key va nhat ky. }
procedure CurUninstallStepChanged(CurStep: TUninstallStep);
var
  ThuMucDuLieu: String;
begin
  if CurStep <> usPostUninstall then
    Exit;
  if UninstallSilent then
    Exit;
  ThuMucDuLieu := ExpandConstant('{localappdata}\Guzz');
  if not DirExists(ThuMucDuLieu) then
    Exit;
  if MsgBox(FmtMessage(CustomMessage('HoiXoaDuLieu'), [ThuMucDuLieu]),
            mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    DelTree(ThuMucDuLieu, True, True, True);
end;
