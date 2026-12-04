# ============================================================================
#  build.ps1
#  Dong goi Guzz thanh mot file cai dat: out\GuzzSetup-<phien ban>.exe
#
#  Can: Inno Setup 6 (iscc.exe). Chua co thi:
#      scoop bucket add extras; scoop install inno-setup      (khong can admin)
#      winget install -e --id JRSoftware.InnoSetup
#
#  Thu muc app phai da chay install.ps1 (co runtime\python va runtime\ffmpeg),
#  vi file cai dat mang san ca runtime - may dich khong can Python hay mang.
#
#  Cach chay:
#      powershell -ExecutionPolicy Bypass -File .\build.ps1
#      .\build.ps1 -Nhanh                 # nen nhanh, de build thu (file to hon)
#      .\build.ps1 -NguonApp D:\Guzz -PhienBan 1.1.0
#
#  Viet cho Windows PowerShell 5.1, chay duoc ca PowerShell 7.
# ============================================================================

param(
    [string]$NguonApp = "",
    [string]$ThuMucRa = "",
    [string]$PhienBan = "",
    [switch]$Nhanh,
    [switch]$BoQuaAnh
)

$ErrorActionPreference = "Stop"

$GocScript = Split-Path -Parent $MyInvocation.MyCommand.Path
# Mac dinh: goc repo, ngay tren thu muc installer.
if (-not $NguonApp) { $NguonApp = Split-Path -Parent $GocScript }
if (-not $ThuMucRa) { $ThuMucRa = Join-Path $GocScript "out" }
$Iss = Join-Path $GocScript "guzz.iss"
$ThuMucAnh = Join-Path $GocScript "assets"

function Bao($chu, $mau = "Cyan") { Write-Host $chu -ForegroundColor $mau }

function Dung($chu) {
    Write-Host $chu -ForegroundColor Red
    exit 1
}

function Kich-Thuoc($duongDan) {
    $t = Get-ChildItem -LiteralPath $duongDan -Recurse -File -Force -ErrorAction SilentlyContinue |
         Measure-Object -Property Length -Sum
    return $t.Sum
}

# ---------------------------------------------------------------------------
#  Kiem tra dau vao
# ---------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $NguonApp)) { Dung "Khong thay thu muc app: $NguonApp" }
$NguonApp = (Resolve-Path -LiteralPath $NguonApp).Path.TrimEnd('\')

foreach ($can in @("gui\main.py", "runtime\python\pythonw.exe", "runtime\ffmpeg\ffmpeg.exe",
                   "gui\assets\icon.ico", "install.ps1")) {
    if (-not (Test-Path -LiteralPath (Join-Path $NguonApp $can))) {
        Dung "Thieu $can trong $NguonApp. Chay install.ps1 trong thu muc app truoc khi dong goi."
    }
}

# Phien ban lay tu gui\paths.py de file cai dat va app luon khop nhau.
if (-not $PhienBan) {
    $paths = Get-Content -LiteralPath (Join-Path $NguonApp "gui\paths.py") -Raw
    if ($paths -match 'VERSION\s*=\s*"([^"]+)"') {
        $PhienBan = $Matches[1]
    } else {
        Dung "Khong doc duoc VERSION trong gui\paths.py, hay dung -PhienBan."
    }
}
if ($PhienBan -notmatch '^\d+(\.\d+){1,3}$') {
    Dung "PhienBan phai dang so nhu 1.0.0 (dang co: $PhienBan)"
}

# ---------------------------------------------------------------------------
#  Tim iscc.exe
# ---------------------------------------------------------------------------
$Iscc = $null
$cmd = Get-Command iscc.exe -ErrorAction SilentlyContinue
if ($cmd) { $Iscc = $cmd.Source }
if (-not $Iscc) {
    foreach ($p in @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
                     "$env:USERPROFILE\scoop\apps\inno-setup\current\ISCC.exe",
                     "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
                     "$env:ProgramFiles\Inno Setup 6\ISCC.exe")) {
        if (Test-Path -LiteralPath $p) { $Iscc = $p; break }
    }
}
if (-not $Iscc) {
    Dung @"
Khong thay Inno Setup (iscc.exe). Cai bang mot trong hai cach:
    scoop bucket add extras; scoop install inno-setup
    winget install -e --id JRSoftware.InnoSetup
"@
}

# ---------------------------------------------------------------------------
#  Anh cho trinh cai dat: lay icon.png dat giua nen trang, xuat BMP 24-bit.
#  Inno chon anh theo do phong to man hinh (100 / 125 / 150 / 200%).
# ---------------------------------------------------------------------------
function Tao-Anh-Wizard {
    $png = Join-Path $NguonApp "gui\assets\icon.png"
    if (-not (Test-Path -LiteralPath $png)) { return $false }
    try {
        Add-Type -AssemblyName System.Drawing -ErrorAction Stop
    } catch {
        Bao "Khong nap duoc System.Drawing, dung anh mac dinh cua Inno." "Yellow"
        return $false
    }

    New-Item -ItemType Directory -Force -Path $ThuMucAnh | Out-Null
    $goc = [System.Drawing.Image]::FromFile($png)
    try {
        $bo = @(
            @{ ten = "wizard-large";     w = 164; h = 314; ti = 0.54; doc = 0.20 },
            @{ ten = "wizard-large-125"; w = 205; h = 393; ti = 0.54; doc = 0.20 },
            @{ ten = "wizard-large-150"; w = 246; h = 471; ti = 0.54; doc = 0.20 },
            @{ ten = "wizard-large-200"; w = 328; h = 628; ti = 0.54; doc = 0.20 },
            @{ ten = "wizard-small";     w = 55;  h = 55;  ti = 0.82; doc = -1 },
            @{ ten = "wizard-small-125"; w = 69;  h = 69;  ti = 0.82; doc = -1 },
            @{ ten = "wizard-small-150"; w = 83;  h = 83;  ti = 0.82; doc = -1 },
            @{ ten = "wizard-small-200"; w = 110; h = 110; ti = 0.82; doc = -1 }
        )
        foreach ($a in $bo) {
            $bmp = New-Object System.Drawing.Bitmap($a.w, $a.h, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            try {
                $g.Clear([System.Drawing.Color]::White)
                $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
                $canh = [int][Math]::Round($a.w * $a.ti)
                $x = [int][Math]::Round(($a.w - $canh) / 2)
                # doc = -1: dat giua theo chieu doc (anh nho o goc tren phai cua trinh cai).
                if ($a.doc -lt 0) { $y = [int][Math]::Round(($a.h - $canh) / 2) }
                else { $y = [int][Math]::Round($a.h * $a.doc) }
                $g.DrawImage($goc, $x, $y, $canh, $canh)
            } finally {
                $g.Dispose()
            }
            $bmp.Save((Join-Path $ThuMucAnh "$($a.ten).bmp"), [System.Drawing.Imaging.ImageFormat]::Bmp)
            $bmp.Dispose()
        }
    } finally {
        $goc.Dispose()
    }
    return $true
}

if ($BoQuaAnh) {
    Bao "Bo qua buoc tao anh (-BoQuaAnh)." "Yellow"
} else {
    if (Tao-Anh-Wizard) { Bao "Da tao anh trinh cai dat trong $ThuMucAnh" }
}

# ---------------------------------------------------------------------------
#  Bien dich
# ---------------------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $ThuMucRa | Out-Null
$ThuMucRa = (Resolve-Path -LiteralPath $ThuMucRa).Path.TrimEnd('\')

$coNguoiNoi = Test-Path -LiteralPath (Join-Path $NguonApp "runtime\nguoi_noi")
$bytes = Kich-Thuoc $NguonApp

Bao "==== Dong goi Guzz $PhienBan ====" "Green"
Bao "  Nguon    : $NguonApp  ($([Math]::Round($bytes / 1GB, 2)) GB ca thu muc)"
Bao "  Ra       : $ThuMucRa"
Bao "  Inno     : $Iscc"
Bao "  Nen      : $(if ($Nhanh) { 'lzma2/fast (build thu)' } else { 'lzma2/max' })"
if ($coNguoiNoi) {
    Bao "  runtime\nguoi_noi co trong nguon nhung KHONG dong goi (vai GB, cai sau tu trong app)." "Yellow"
}

$thamSo = @(
    "/DNguonApp=$NguonApp",
    "/DPhienBan=$PhienBan",
    "/DThuMucRa=$ThuMucRa"
)
if ($Nhanh) { $thamSo += "/DNen=lzma2/fast" }
$thamSo += $Iss

$dongHo = [Diagnostics.Stopwatch]::StartNew()
& $Iscc @thamSo
if ($LASTEXITCODE -ne 0) { Dung "iscc that bai (ma $LASTEXITCODE)." }
$dongHo.Stop()

$ra = Join-Path $ThuMucRa "GuzzSetup-$PhienBan.exe"
if (-not (Test-Path -LiteralPath $ra)) { Dung "Khong thay file ket qua: $ra" }
$mb = [Math]::Round((Get-Item -LiteralPath $ra).Length / 1MB, 1)

Bao ""
Bao "Xong sau $([Math]::Round($dongHo.Elapsed.TotalMinutes, 1)) phut." "Green"
Bao "  $ra  ($mb MB)" "Green"
Bao ""
Bao "Thu tren may khac: chep file nay sang roi bam hai lan. Khong can admin, khong can mang." "White"
