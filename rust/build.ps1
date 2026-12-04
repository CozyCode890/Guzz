# ============================================================================
#  rust\build.ps1
#  Build module Rust guzz_native (xu ly am thanh + tach nguoi noi ONNX) va chep ra
#  <goc repo>\guzz_native.pyd, cho app import thang.
#
#      powershell -ExecutionPolicy Bypass -File .\rust\build.ps1
#      .\rust\build.ps1 -Test        # chay them cargo test
#
#  Can Rust (https://rustup.rs). Muc CPU dat trong rust\.cargo\config.toml.
# ============================================================================
param([switch]$Test)

$ErrorActionPreference = "Stop"
$RustDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $RustDir
$Manifest = Join-Path $RustDir "Cargo.toml"

if (-not (Get-Command cargo.exe -ErrorAction SilentlyContinue)) {
    Write-Host "Khong thay cargo. Cai Rust tai https://rustup.rs roi chay lai." -ForegroundColor Red
    exit 1
}

# pyo3 lay cau hinh (va python3.lib) tu Python cua runtime neu co; test binary can python3.dll trong PATH.
$RuntimePython = Join-Path $AppDir "runtime\python\python.exe"
if (Test-Path $RuntimePython) {
    $env:PYO3_PYTHON = $RuntimePython
    $env:PATH = (Split-Path -Parent $RuntimePython) + ";" + $env:PATH
}

& cargo build --release --manifest-path $Manifest
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Test) {
    & cargo test --release --manifest-path $Manifest
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$dll = Join-Path $RustDir "target\release\guzz_native.dll"
$pyd = Join-Path $AppDir "guzz_native.pyd"
try {
    Copy-Item -Force $dll $pyd
} catch {
    Write-Host "Khong ghi de duoc $pyd (Guzz dang mo?). Dong app roi chay lai." -ForegroundColor Red
    exit 1
}
Write-Host "Da build: $pyd" -ForegroundColor Green
