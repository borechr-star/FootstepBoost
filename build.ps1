# 构建 FootstepBoost 单文件 exe
# 用法：.\build.ps1 -Python "C:\Path\To\python.exe"   （需 64 位 Python 3.10+ 且 tkinter 可用）
param(
    [string]$Python = "",
    [string]$Venv = "$env:TEMP\footstepboost_build_venv",
    [switch]$Sign
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not $Python) {
    if ($env:FOOTSTEPBOOST_PYTHON) { $Python = $env:FOOTSTEPBOOST_PYTHON }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $Python = (Get-Command python).Source }
}
if (-not $Python) { throw "未找到 Python，请用 -Python 指定解释器路径" }

& $Python -c "import tkinter, sys; assert sys.maxsize > 2**32; print('Python 环境正常', sys.version.split()[0])"

if (-not (Test-Path "$Venv\Scripts\python.exe")) {
    Write-Host "创建构建 venv: $Venv"
    & $Python -m venv $Venv
}
$vpy = "$Venv\Scripts\python.exe"
& $vpy -m pip install --disable-pip-version-check --no-input -r requirements.txt pyinstaller

if (Test-Path build) { Remove-Item -Recurse -Force build }
if (Test-Path dist\FootstepBoost.exe) { Remove-Item -Force dist\FootstepBoost.exe }

& $vpy -m PyInstaller --noconfirm --onefile --windowed --name FootstepBoost `
    --icon assets\icon.ico `
    --version-file assets\version_info.txt `
    --add-data "assets\icon.ico;assets" `
    --collect-all sounddevice `
    --collect-all pystray `
    --exclude-module matplotlib --exclude-module pandas `
    app.py

Write-Host ""
Write-Host "构建完成: $root\dist\FootstepBoost.exe"
Write-Host ("大小: {0:N1} MB" -f ((Get-Item dist\FootstepBoost.exe).Length / 1MB))

if ($Sign) {
    Write-Host ""
    & (Join-Path $root "tools\sign.ps1") -Exe (Join-Path $root "dist\FootstepBoost.exe") -CreateCert
}
