# 检测报告自动生成系统 · Windows 启动（由仓库根目录的 启动录入界面.bat 调用）
#
# 中文提示都放在这里而不是 .bat 里：.bat 中的中文在英文系统语言的 Windows 上会被拆错（cmd 的已知问题），
# PowerShell 读带 BOM 的 UTF-8 文件、用 Unicode 输出，不受系统语言影响。本文件须保存为 UTF-8（带 BOM）。
#
# 第一次运行：建虚拟环境 .venv、安装程序、在桌面放“检测报告系统”快捷方式；
# pyproject.toml 更新后自动重新安装；仓库移动位置后自动更新桌面快捷方式。

# 注意：不要设 $ErrorActionPreference = 'Stop'。Windows PowerShell 5.1 下，原生程序（python、pip）
# 往 stderr 写的警告会因此变成终止错误。原生程序是否成功一律看 $LASTEXITCODE。

$Repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Repo
$Host.UI.RawUI.WindowTitle = '检测报告自动生成系统'

function Fail([string]$Message) {
    Write-Host ''
    Write-Host "  × $Message" -ForegroundColor Red
    Write-Host ''
    Read-Host '  按回车键关闭窗口' | Out-Null
    exit 1
}

if (-not (Test-Path -LiteralPath (Join-Path $Repo 'pyproject.toml'))) {
    Fail "没有找到程序文件（pyproject.toml）。请在程序文件夹里双击“启动录入界面.bat”，不要把它单独拷到别处。"
}

$VenvPython = Join-Path $Repo '.venv\Scripts\python.exe'
$VersionCheck = 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'

# 1. 第一次运行：建虚拟环境（需要 Python 3.11 或更新版本）
if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host '  第一次运行，正在准备运行环境（只需一次，约 1～2 分钟）……'
    $Python = $null
    # py 是 python.org 安装包自带的启动器；python 可能是微软商店的占位程序，运行会失败，自然被跳过
    foreach ($Candidate in @(@{ Exe = 'py'; Args = @('-3') }, @{ Exe = 'python'; Args = @() })) {
        if (Get-Command $Candidate.Exe -ErrorAction SilentlyContinue) {
            $CheckArgs = $Candidate.Args + @('-c', $VersionCheck)
            & $Candidate.Exe @CheckArgs 2>$null
            if ($LASTEXITCODE -eq 0) { $Python = $Candidate; break }
        }
    }
    if ($null -eq $Python) {
        Fail '没有找到 Python 3.11 或更新版本。请从 https://www.python.org/downloads/ 下载安装（安装时勾选“Add python.exe to PATH”），然后再双击启动脚本。'
    }
    $VenvArgs = $Python.Args + @('-m', 'venv', '.venv')
    & $Python.Exe @VenvArgs
    if ($LASTEXITCODE -ne 0) { Fail '创建运行环境失败。' }
}

# 2. 安装或更新程序（第一次运行，或 pyproject.toml 比上次安装新时）
$Marker = Join-Path $Repo '.venv\installed.txt'
$Project = Join-Path $Repo 'pyproject.toml'
if (-not (Test-Path -LiteralPath $Marker) -or
    (Get-Item -LiteralPath $Project).LastWriteTime -gt (Get-Item -LiteralPath $Marker).LastWriteTime) {
    Write-Host '  正在安装程序……'
    & $VenvPython -m pip install -q --disable-pip-version-check -e .
    if ($LASTEXITCODE -ne 0) { Fail '安装失败，请检查网络后重试。' }
    Set-Content -LiteralPath $Marker -Value (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
}

# 3. 桌面快捷方式：没有时创建，指向的位置不对（仓库移动过）时更新。桌面在 OneDrive 里也能找到。
try {
    $Desktop = [Environment]::GetFolderPath('Desktop')
    $Link = Join-Path $Desktop '检测报告系统.lnk'
    $Target = Join-Path $Repo '启动录入界面.bat'
    $Shell = New-Object -ComObject WScript.Shell
    $Existed = Test-Path -LiteralPath $Link
    $Shortcut = $Shell.CreateShortcut($Link)
    if (-not $Existed -or $Shortcut.TargetPath -ne $Target) {
        $Shortcut.TargetPath = $Target
        $Shortcut.WorkingDirectory = $Repo
        $Shortcut.Description = '检测报告自动生成系统'
        $Shortcut.Save()
        Write-Host '  已在桌面放好快捷方式“检测报告系统”，以后双击它即可启动。' -ForegroundColor Green
    }
} catch {
    Write-Host "  （没能创建桌面快捷方式：$($_.Exception.Message)。不影响使用，以后仍可双击程序文件夹里的启动脚本。）" -ForegroundColor Yellow
}

# 4. 启动（会自动打开浏览器；关闭本窗口即停止）
& $VenvPython -m reportgen.web @args
if ($LASTEXITCODE -ne 0) { Fail '程序异常退出，请把上面的提示截图发给开发人员。' }
