# ============================================================================
#  install.ps1
#  Tao runtime CUC BO cho Guzz ngay trong thu muc app, khong dung Python / ffmpeg
#  cua he thong. Nho vay sau nay dong goi ban cai dat chi can chep ca thu muc.
#
#      runtime\python\      Python standalone (uv tai ve) + thu vien cua app, dung phien ban
#                           ghim trong uv.lock (khai bao o pyproject.toml)
#      runtime\ffmpeg\      ffmpeg.exe
#      runtime\nguoi_noi\   (tuy chon) Python standalone + torch + pyannote.audio
#                           (giu ten thu muc cu de GoogleAITranscribe dung chung duoc)
#
#  Viet cho Windows PowerShell 5.1 (co san tren Windows 10), chay duoc ca PowerShell 7.
#
#  Cach chay: chuot phai file nay -> "Run with PowerShell", hoac mo PowerShell tai
#  thu muc app roi go:
#      powershell -ExecutionPolicy Bypass -File .\install.ps1
#
#  Tuy chon:
#      -Diarization      cai them runtime nhan dien nguoi noi (torch, vai GB)
#      -DiarizationOnly  chi cai runtime nhan dien nguoi noi
#      -Cpu              torch ban CPU (may khong co GPU NVIDIA)
#      -CudaTag cu128    chon ban CUDA cua torch (mac dinh: cu126, loi thi thu cu128)
#      -NoShortcut       khong tao shortcut o Desktop / Start Menu
#      -Uninstall        xoa thu muc runtime va shortcut (giu nguyen du lieu, config)
#  (ten tuy chon cu -NguoiNoi, -ChiNguoiNoi, -KhongShortcut, -GoBo van dung duoc)
# ============================================================================

param(
    [Alias("NguoiNoi")][switch]$Diarization,
    [Alias("ChiNguoiNoi")][switch]$DiarizationOnly,
    [switch]$Cpu,
    [string]$CudaTag = "",
    [Alias("KhongShortcut")][switch]$NoShortcut,
    [Alias("GoBo")][switch]$Uninstall
)

$ErrorActionPreference = "Stop"
# Thanh tien do cua Invoke-WebRequest tren PowerShell 5.1 lam tai file cham di hang chuc lan.
$ProgressPreference = "SilentlyContinue"
# Windows 10 ban cu mac dinh TLS 1.0, python.org va pypi tu choi.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$PythonVersion = "3.12.10"
# uv: dung ban co san tren may (PATH), khong co thi tai dung ban nay vao thu muc tam.
$UvVersion = "0.12.3"
$TorchVersion = "2.14.0"
$TorchaudioVersion = "2.11.0"

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Runtime = Join-Path $AppDir "runtime"
$PyApp = Join-Path $Runtime "python"
$PyDiarization = Join-Path $Runtime "nguoi_noi"
$FfmpegDir = Join-Path $Runtime "ffmpeg"
$DownloadDir = Join-Path $Runtime "_tai_ve"
$Icon = Join-Path $AppDir "gui\assets\icon.ico"
$MainPy = Join-Path $AppDir "gui\main.py"
$Shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Guzz.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "Guzz.lnk")
)

function Write-Info($text, $color = "Cyan") { Write-Host $text -ForegroundColor $color }

function Stop-Install($text) {
    Write-Host $text -ForegroundColor Red
    exit 1
}

if ($Uninstall) {
    foreach ($s in $Shortcuts) { Remove-Item -Path $s -Force -ErrorAction SilentlyContinue }
    Remove-Item -Recurse -Force $Runtime -ErrorAction SilentlyContinue
    Write-Info "Da xoa $Runtime va shortcut. Du lieu (config, nhat ky) van con." "Yellow"
    exit 0
}

if ([Environment]::OSVersion.Version.Major -lt 10) {
    Stop-Install "Guzz can Windows 10 tro len."
}
if (-not [Environment]::Is64BitOperatingSystem) {
    Stop-Install "Guzz can Windows 64-bit."
}

New-Item -ItemType Directory -Force -Path $DownloadDir | Out-Null

function Get-RemoteFile($url, $target) {
    if (Test-Path $target) { return }
    Write-Info "Tai $url"
    $partial = "$target.part"
    Invoke-WebRequest -Uri $url -OutFile $partial -UseBasicParsing
    Move-Item -Force $partial $target
}

# Out-Host: trong mot ham PowerShell, output cua lenh ngoai se bi gop vao gia tri tra ve.
function Invoke-Exe($exe, [string[]]$arguments) {
    & $exe @arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { Stop-Install "Lenh that bai (ma $LASTEXITCODE): $exe $($arguments -join ' ')" }
}

# PowerShell 5.1: chuyen huong stderr cua lenh ngoai khi ErrorActionPreference = Stop
# bien moi dong stderr thanh loi va dung ca script.
function Invoke-ExeQuiet($exe, [string[]]$arguments) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $exe @arguments *> $null
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    return $code
}

# ---------------------------------------------------------------------------
#  uv: quan ly Python va thu vien. Co san tren may thi dung, khong thi tai ban ghim.
# ---------------------------------------------------------------------------
function Get-Uv {
    $cmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $dir = Join-Path $DownloadDir "uv"
    $uv = Get-ChildItem -Path $dir -Recurse -Filter "uv.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $uv) {
        $zip = Join-Path $DownloadDir "uv-$UvVersion.zip"
        Get-RemoteFile "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip" $zip
        Expand-Archive -Path $zip -DestinationPath $dir -Force
        $uv = Get-ChildItem -Path $dir -Recurse -Filter "uv.exe" | Select-Object -First 1
        if (-not $uv) { Stop-Install "Khong thay uv.exe trong $zip" }
    }
    return $uv.FullName
}

# ---------------------------------------------------------------------------
#  Python standalone (python-build-standalone, uv tai ve): chep ca thu muc sang may khac
#  van chay, nen installer dong goi duoc. Khong dang ky vao Windows, khong them PATH.
#  -ReplaceEmbedded: thu muc dang la Python embeddable cu (co python3xx._pth) thi thay moi.
# ---------------------------------------------------------------------------
function New-StandalonePython($folder, [switch]$ReplaceEmbedded) {
    $py = Join-Path $folder "python.exe"
    $embedded = Get-ChildItem -Path $folder -Filter "python*._pth" -ErrorAction SilentlyContinue
    if ($ReplaceEmbedded -and $embedded) {
        Write-Info "Thay Python embeddable cu trong $folder bang Python standalone" "Yellow"
        Remove-Item -Recurse -Force $folder
    }
    if (-not (Test-Path $py)) {
        $store = Join-Path $DownloadDir "python"
        $previous = $env:UV_PYTHON_INSTALL_DIR
        $env:UV_PYTHON_INSTALL_DIR = $store
        try {
            Invoke-Exe $Uv @("python", "install", $PythonVersion, "--no-bin", "--no-registry")
        } finally {
            $env:UV_PYTHON_INSTALL_DIR = $previous
        }
        $src = Get-ChildItem -Path $store -Directory -Filter "cpython-$PythonVersion-*" | Select-Object -First 1
        if (-not $src) { Stop-Install "uv khong tai duoc Python $PythonVersion" }
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $folder) | Out-Null
        Move-Item $src.FullName $folder
        # Thu muc nay chi app dung: cho uv cai thang goi vao, khong can venv.
        Get-ChildItem -Path (Join-Path $folder "Lib") -Filter "EXTERNALLY-MANAGED" -ErrorAction SilentlyContinue |
            Remove-Item -Force
    }
    return $py
}

# Cai DUNG cac goi trong uv.lock vao runtime\python (go ca goi thua).
function Install-AppPackages($py) {
    $lock = Join-Path $DownloadDir "requirements.lock.txt"
    Invoke-Exe $Uv @("export", "--project", $AppDir, "--frozen", "--no-dev", "--no-emit-project",
                     "--quiet", "--output-file", $lock)
    # copy: runtime phai tu du, khong dung chung file (hardlink) voi cache cua uv.
    Invoke-Exe $Uv @("pip", "sync", "--python", $py, "--link-mode", "copy", $lock)
}

# ---------------------------------------------------------------------------
#  ffmpeg: chep ffmpeg dang co tren may (ke ca ban scoop), khong co thi tai ban essentials.
# ---------------------------------------------------------------------------
function Find-SystemFfmpeg {
    $cmd = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { return $null }
    $path = $cmd.Source
    # Scoop dat mot "shim" nho trong PATH; file .shim canh no ghi duong dan that.
    $shim = [IO.Path]::ChangeExtension($path, ".shim")
    if (Test-Path $shim) {
        foreach ($line in Get-Content $shim) {
            if ($line -match '^\s*path\s*=\s*"?([^"]+)"?\s*$') { return $Matches[1] }
        }
    }
    return $path
}

function Install-Ffmpeg {
    $target = Join-Path $FfmpegDir "ffmpeg.exe"
    if (Test-Path $target) { Write-Info "ffmpeg da co: $target"; return }
    New-Item -ItemType Directory -Force -Path $FfmpegDir | Out-Null
    $existing = Find-SystemFfmpeg
    if ($existing -and (Test-Path $existing)) {
        Write-Info "Chep ffmpeg tu $existing"
        Copy-Item $existing $target
        return
    }
    $zip = Join-Path $DownloadDir "ffmpeg-release-essentials.zip"
    Get-RemoteFile "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $zip
    $extracted = Join-Path $DownloadDir "ffmpeg"
    Expand-Archive -Path $zip -DestinationPath $extracted -Force
    $exe = Get-ChildItem -Path $extracted -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
    if (-not $exe) { Stop-Install "Khong thay ffmpeg.exe trong $zip" }
    Copy-Item $exe.FullName $target
    Remove-Item -Recurse -Force $extracted -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------------------
#  Shortcut
# ---------------------------------------------------------------------------
function New-Shortcuts {
    $pythonw = Join-Path $PyApp "pythonw.exe"
    $shell = New-Object -ComObject WScript.Shell
    foreach ($s in $Shortcuts) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $s) | Out-Null
        $lnk = $shell.CreateShortcut($s)
        $lnk.TargetPath = $pythonw
        $lnk.Arguments = "`"$MainPy`""
        $lnk.WorkingDirectory = $AppDir
        if (Test-Path $Icon) { $lnk.IconLocation = "$Icon,0" }
        $lnk.Description = "Guzz - chuyen am thanh va video thanh ban chep loi bang Google AI Studio"
        $lnk.Save()
        Write-Info "Da tao shortcut: $s" "Green"
    }
}

# ---------------------------------------------------------------------------
#  1. Runtime cua app
# ---------------------------------------------------------------------------
$Uv = Get-Uv

if (-not $DiarizationOnly) {
    Write-Info "==== Runtime cua app ====" "Green"
    $py = New-StandalonePython $PyApp -ReplaceEmbedded
    Install-AppPackages $py
    Install-Ffmpeg
    Invoke-Exe $py @("-c", "import numpy, scipy, noisereduce, PySide6.QtNetwork, PySide6.QtSvgWidgets, qfluentwidgets; print('App runtime OK, PySide6', PySide6.__version__)")
    if (-not $NoShortcut) { New-Shortcuts }
}

# ---------------------------------------------------------------------------
#  2. Runtime nhan dien nguoi noi
# ---------------------------------------------------------------------------
if ($Diarization -or $DiarizationOnly) {
    Write-Info "==== Runtime nhan dien nguoi noi (torch + pyannote.audio) ====" "Green"
    # Runtime cu (embeddable + vai GB torch) van chay duoc: giu nguyen, chi cai them goi.
    $py = New-StandalonePython $PyDiarization

    if ($Cpu) {
        $tags = @("cpu")
    } elseif ($CudaTag) {
        $tags = @($CudaTag)
    } elseif (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
        $tags = @("cu126", "cu128")
    } else {
        Write-Info "Khong thay GPU NVIDIA (nvidia-smi), cai torch ban CPU." "Yellow"
        $tags = @("cpu")
    }

    $torchInstalled = $false
    foreach ($tag in $tags) {
        Write-Info "Cai torch $TorchVersion + torchaudio $TorchaudioVersion ($tag)..."
        & $Uv pip install --python $py --link-mode copy "torch==$TorchVersion" "torchaudio==$TorchaudioVersion" --index-url "https://download.pytorch.org/whl/$tag" | Out-Host
        if ($LASTEXITCODE -eq 0) { $torchInstalled = $true; break }
        Write-Info "Ban $tag khong cai duoc, thu ban khac..." "Yellow"
    }
    if (-not $torchInstalled) { Stop-Install "Khong cai duoc torch." }

    Invoke-Exe $Uv @("pip", "install", "--python", $py, "--link-mode", "copy", "-r", (Join-Path $AppDir "requirements_diarization.txt"))
    Invoke-Exe $py @("-c", "import torch, pyannote.audio; print('torch', torch.__version__, '| CUDA:', torch.cuda.is_available(), '| pyannote', pyannote.audio.__version__)")

    Write-Info ""
    Write-Info "==== VIEC BAN CAN TU LAM (chi mot lan) ====" "Green"
    Write-Info "1. Dang nhap https://huggingface.co, mo trang model va bam dong y dieu khoan:" "White"
    Write-Info "      https://huggingface.co/pyannote/speaker-diarization-community-1" "White"
    Write-Info "2. Tao token loai 'Read' tai https://huggingface.co/settings/tokens" "White"
    Write-Info "3. Mo Guzz -> trang Nhan dien nguoi noi -> dan token -> Kiem tra moi truong." "White"
}

Remove-Item -Recurse -Force $DownloadDir -ErrorAction SilentlyContinue
Write-Info ""
Write-Info "Xong. Mo app bang shortcut Guzz, hoac: `"$(Join-Path $PyApp 'pythonw.exe')`" `"$MainPy`"" "Green"
