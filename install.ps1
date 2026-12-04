# ============================================================================
#  install.ps1
#  Tao runtime CUC BO cho Guzz ngay trong thu muc app, khong dung Python / ffmpeg
#  cua he thong. Nho vay sau nay dong goi ban cai dat chi can chep ca thu muc.
#
#      runtime\python\      Python standalone (uv tai ve) + thu vien cua app, dung phien ban
#                           ghim trong uv.lock (khai bao o pyproject.toml)
#      runtime\ffmpeg\      ffmpeg.exe
#      runtime\diarization\ onnxruntime (DirectML) + model ONNX cho tach nguoi noi native
#                           (engine mac dinh, chay trong guzz_native.pyd, ~70 MB)
#      runtime\nguoi_noi\   (tuy chon, engine pyannote) Python standalone + torch + pyannote.audio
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
#      -NativeOnly       chi cai runtime tach nguoi noi native (nut Cai dat cua app goi, app dang mo van chay)
#      -Cpu              torch ban CPU (may khong co GPU NVIDIA)
#      -CudaTag cu128    chon ban CUDA cua torch (mac dinh: cu126, loi thi thu cu128)
#      -NoShortcut       khong tao shortcut o Desktop / Start Menu
#      -Uninstall        xoa thu muc runtime va shortcut (giu nguyen du lieu, config)
#  (ten tuy chon cu -NguoiNoi, -ChiNguoiNoi, -KhongShortcut, -GoBo van dung duoc)
# ============================================================================

param(
    [Alias("NguoiNoi")][switch]$Diarization,
    [Alias("ChiNguoiNoi")][switch]$DiarizationOnly,
    [switch]$NativeOnly,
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
$NativeDiarizationDir = Join-Path $Runtime "diarization"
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
#  Runtime tach nguoi noi native (guzz_native.pyd chay ONNX): onnxruntime ban DirectML (moi GPU
#  Windows, khong can CUDA) + model segmentation-3.0 va CAM++. Tai khoang 230 MB, giu lai ~70 MB.
#  Moi tep deu kiem SHA-256: tai hong hay bi thay thi dung.
# ---------------------------------------------------------------------------
$OrtVersion = "1.24.4"
$DmlVersion = "1.15.4"
$SherpaModels = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
$NativeFiles = @(
    @{ Target = "onnxruntime.dll"; Sha = "e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40"
       Zip = "ort"; Entry = "runtimes/win-x64/native/onnxruntime.dll" },
    @{ Target = "onnxruntime_providers_shared.dll"; Sha = "265c8daf29637cb259cac8be9f08f2cd45f3883f0f0e4949cbfddd5b4cbec3b6"
       Zip = "ort"; Entry = "runtimes/win-x64/native/onnxruntime_providers_shared.dll" },
    @{ Target = "DirectML.dll"; Sha = "9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1"
       Zip = "dml"; Entry = "bin/x64-win/DirectML.dll" },
    @{ Target = "models\segmentation-3.0.onnx"; Sha = "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"
       Tar = "sherpa-onnx-pyannote-segmentation-3-0/model.onnx" },
    @{ Target = "models\segmentation-3.0.LICENSE"; Sha = "14d7016ad68e7394d6e6b78d96cc2ae431c905287b89674cfdf021e79e62b8ba"
       Tar = "sherpa-onnx-pyannote-segmentation-3-0/LICENSE" },
    # Ban phat hanh cua sherpa-onnx tung bi thay tep cung ten: lay tu HuggingFace, ghim theo commit.
    @{ Target = "models\campplus_zh_en_advanced.onnx"; Sha = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"
       Url = "https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/a8055d6daef723a6a4ecf4de233708575bf4994f/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx" }
)
$NativeDownloads = @{
    ort = "https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime.directml/$OrtVersion/microsoft.ml.onnxruntime.directml.$OrtVersion.nupkg"
    dml = "https://api.nuget.org/v3-flatcontainer/microsoft.ai.directml/$DmlVersion/microsoft.ai.directml.$DmlVersion.nupkg"
    tar = "$SherpaModels/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
}

function Test-Sha($path, $sha) {
    return (Test-Path $path) -and ((Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLower() -eq $sha)
}

# Lay mot tep trong goi .nupkg (la file zip) ma khong giai nen ca goi (goi DirectML ~200 MB).
function Copy-ZipEntry($zip, $entry, $target) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $item = $archive.GetEntry($entry)
        if (-not $item) { Stop-Install "Khong thay $entry trong $zip" }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($item, $target, $true)
    } finally {
        $archive.Dispose()
    }
}

function Install-NativeDiarization {
    New-Item -ItemType Directory -Force -Path (Join-Path $NativeDiarizationDir "models") | Out-Null
    foreach ($f in $NativeFiles) {
        $target = Join-Path $NativeDiarizationDir $f.Target
        if (Test-Sha $target $f.Sha) { continue }
        if ($f.Zip) {
            $zip = Join-Path $DownloadDir "$($f.Zip).nupkg"
            Get-RemoteFile $NativeDownloads[$f.Zip] $zip
            Copy-ZipEntry $zip $f.Entry $target
        } elseif ($f.Tar) {
            $tar = Join-Path $DownloadDir "segmentation.tar.bz2"
            Get-RemoteFile $NativeDownloads.tar $tar
            $out = Join-Path $DownloadDir "segmentation"
            New-Item -ItemType Directory -Force -Path $out | Out-Null
            # tar.exe co san tu Windows 10 1803.
            Invoke-Exe "tar.exe" @("-xjf", $tar, "-C", $out, $f.Tar)
            Copy-Item -Force (Join-Path $out $f.Tar) $target
        } else {
            Get-RemoteFile $f.Url $target
        }
        if (-not (Test-Sha $target $f.Sha)) {
            Remove-Item -Force $target -ErrorAction SilentlyContinue
            Stop-Install "Tep $($f.Target) tai ve sai ma SHA-256, da xoa. Chay lai install.ps1."
        }
        Write-Info "  $($f.Target)"
    }
    Write-Info "Runtime tach nguoi noi native: $NativeDiarizationDir" "Green"
}

# guzz_native.pyd (Rust): ban cai dat mang san. Ban chay tu ma nguon thi build bang cargo neu co.
function Install-NativeModule {
    $pyd = Join-Path $AppDir "guzz_native.pyd"
    if (Test-Path $pyd) { Write-Info "guzz_native.pyd da co"; return }
    if (-not (Get-Command cargo.exe -ErrorAction SilentlyContinue)) {
        Write-Info "Chua co guzz_native.pyd va may khong co Rust (cargo): app chay ban Python cham hon va khong tach nguoi noi native duoc. Cai Rust (https://rustup.rs) roi chay rust\build.ps1." "Yellow"
        return
    }
    Invoke-Exe "powershell.exe" @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $AppDir "rust\build.ps1"))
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

if ($NativeOnly) {
    # Khong dung runtime\python: app dang mo giu file trong do.
    Write-Info "==== Runtime tach nguoi noi native ====" "Green"
    Install-NativeModule
    Install-NativeDiarization
} elseif (-not $DiarizationOnly) {
    Write-Info "==== Runtime cua app ====" "Green"
    $py = New-StandalonePython $PyApp -ReplaceEmbedded
    Install-AppPackages $py
    Install-Ffmpeg
    Install-NativeModule
    Install-NativeDiarization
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
