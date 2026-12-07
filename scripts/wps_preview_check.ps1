# WPS 预览检测：看 WPS 能不能在后台把报告转成 PDF（为“在网页里预览报告”做可行性试验）
#
# 由程序文件夹里的 WPS预览检测.bat 调用。做的事：
# 1. 用示例数据生成三种报告各一份、室内空气原始记录表一份（output\WPS预览检测\，不含真实信息）；
# 2. 查找 WPS 文字、WPS 表格的自动化接口（KWps.Application / KET.Application 等）；
# 3. 在后台用 WPS 把每份文件导出为 PDF，记录用时；每份最多等 120 秒（防止被 WPS 弹窗挡住）；
# 4. 结果写到 output\WPS预览检测\检测结果.txt，并打开该文件夹。
# 只读取示例文件、导出 PDF，不改动系统和 WPS 的设置。本文件须保存为 UTF-8（带 BOM）。

$Repo = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Repo
$Host.UI.RawUI.WindowTitle = 'WPS 预览检测'
$OutDir = Join-Path $Repo 'output\WPS预览检测'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$Log = Join-Path $OutDir '检测结果.txt'
Set-Content -LiteralPath $Log -Value '' -Encoding UTF8

function Say([string]$Text, [string]$Color = 'Gray') {
    Write-Host $Text -ForegroundColor $Color
    Add-Content -LiteralPath $Log -Value $Text -Encoding UTF8
}

function Finish {
    Write-Host ''
    Write-Host "  检测结果已保存到：$Log" -ForegroundColor Cyan
    Write-Host '  请把这个窗口截图（或把上面的 检测结果.txt）发给开发人员。'
    Start-Process explorer.exe -ArgumentList ('"' + $OutDir + '"')
    Read-Host '  按回车键关闭窗口' | Out-Null
    exit
}

Write-Host ''
Write-Host '  WPS 预览检测' -ForegroundColor Cyan
Write-Host '  开始前请先保存并关闭所有 WPS 窗口（检测会在后台启动 WPS，结束后自动关闭）。'
Read-Host '  准备好后按回车开始' | Out-Null

Say "WPS 预览检测  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Say "Windows：$([Environment]::OSVersion.VersionString)；PowerShell $($PSVersionTable.PSVersion)；64 位进程：$([Environment]::Is64BitProcess)"

# 1. 用示例数据生成要转换的文件
$VenvPython = Join-Path $Repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $VenvPython)) {
    Say '× 没有找到运行环境（.venv）。请先双击“启动录入界面.bat”运行一次，再运行本检测。' 'Red'
    Finish
}
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Say ''
Say '[1] 生成示例文件……'
$Samples = & $VenvPython (Join-Path $Repo 'scripts\preview_samples.py') $OutDir 2>&1
if ($LASTEXITCODE -ne 0) {
    Say '× 生成示例文件失败：' 'Red'
    Say ($Samples | Out-String)
    Finish
}
$Files = @($Samples | ForEach-Object { "$_".Trim() } | Where-Object { $_ -and (Test-Path -LiteralPath $_) })
foreach ($f in $Files) { Say "    $(Split-Path -Leaf $f)" }

# 2. 查找 WPS 的自动化接口
function Find-ProgId([string[]]$Ids) {
    foreach ($Id in $Ids) { if ([Type]::GetTypeFromProgID($Id)) { return $Id } }
    return $null
}
function Describe-ProgId([string]$Id) {
    # 这个接口由哪个程序提供（看注册表里的 LocalServer32）
    try {
        $Clsid = (Get-ItemProperty -LiteralPath "Registry::HKEY_CLASSES_ROOT\$Id\CLSID" -ErrorAction Stop).'(default)'
        $Server = (Get-ItemProperty -LiteralPath "Registry::HKEY_CLASSES_ROOT\CLSID\$Clsid\LocalServer32" -ErrorAction Stop).'(default)'
        return "$Id → $Server"
    } catch {
        return "$Id → 未注册"
    }
}
Say ''
Say '[2] 查找 WPS 的自动化接口……'
foreach ($Id in @('KWps.Application', 'Wps.Application', 'KET.Application', 'Et.Application', 'Word.Application', 'Excel.Application')) {
    Say "    $(Describe-ProgId $Id)"
}
$WriterId = Find-ProgId @('KWps.Application', 'Wps.Application')
$SheetId = Find-ProgId @('KET.Application', 'Et.Application')
if (-not $WriterId) {
    Say '× 没有找到 WPS 文字的自动化接口（KWps.Application）。' 'Red'
    Say '  可能是个人版没有开放，或需要在“WPS 配置工具”里开启。请把这个窗口截图发给开发人员。' 'Yellow'
    Finish
}
$WasRunning = @(Get-Process -Name 'wps', 'et', 'wpp', 'wpscloudsvr' -ErrorAction SilentlyContinue | Where-Object { $_.Name -in 'wps', 'et', 'wpp' })
if ($WasRunning.Count -gt 0) {
    Say "    提示：WPS 正在运行（$($WasRunning.Name -join '、')），检测结束后不会关闭它。" 'Yellow'
}

# 3. 逐个导出 PDF（在单独的后台任务里做，超时就放弃，防止被弹窗挡住）
$Convert = {
    param([string]$ProgId, [string]$Kind, [string]$Src, [string]$Pdf, [bool]$KeepRunning)
    $Result = [ordered]@{ Ok = $false; Seconds = 0; Method = ''; Errors = @(); Version = '' }
    $Watch = [Diagnostics.Stopwatch]::StartNew()
    $App = $null
    try {
        $App = New-Object -ComObject $ProgId
        try { $Result.Version = "$($App.Version) $($App.Build)".Trim() } catch {}
        if (-not $KeepRunning) { try { $App.Visible = $false } catch {} }
        try { $App.DisplayAlerts = 0 } catch {}
        if ($Kind -eq 'doc') {
            $Doc = $App.Documents.Open($Src, $false, $true)
            foreach ($Method in @('ExportAsFixedFormat', 'SaveAs2', 'SaveAs')) {
                try {
                    if ($Method -eq 'ExportAsFixedFormat') { $Doc.ExportAsFixedFormat($Pdf, 17) }
                    elseif ($Method -eq 'SaveAs2') { $Doc.SaveAs2($Pdf, 17) }
                    else { $Doc.SaveAs($Pdf, 17) }
                    if (Test-Path -LiteralPath $Pdf) { $Result.Ok = $true; $Result.Method = $Method; break }
                } catch { $Result.Errors += "${Method}：$($_.Exception.Message)" }
            }
            try { $Doc.Close(0) } catch { $Result.Errors += "关闭文档：$($_.Exception.Message)" }
        } else {
            $Book = $App.Workbooks.Open($Src, 0, $true)
            try {
                $Book.ExportAsFixedFormat(0, $Pdf)
                if (Test-Path -LiteralPath $Pdf) { $Result.Ok = $true; $Result.Method = 'ExportAsFixedFormat' }
            } catch { $Result.Errors += "ExportAsFixedFormat：$($_.Exception.Message)" }
            try { $Book.Close($false) } catch { $Result.Errors += "关闭表格：$($_.Exception.Message)" }
        }
    } catch {
        $Result.Errors += $_.Exception.Message
    } finally {
        $Watch.Stop()
        $Result.Seconds = [math]::Round($Watch.Elapsed.TotalSeconds, 1)
        if ($App -and -not $KeepRunning) { try { $App.Quit() } catch {} }
        if ($App) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($App) }
        [GC]::Collect()
    }
    [pscustomobject]$Result
}

Say ''
Say '[3] 用 WPS 导出 PDF（每份最多等 120 秒）……'
$AllOk = $true
foreach ($Src in $Files) {
    $Name = Split-Path -Leaf $Src
    $IsSheet = $Src.ToLower().EndsWith('.xlsx')
    $ProgId = if ($IsSheet) { $SheetId } else { $WriterId }
    if (-not $ProgId) {
        Say "    × $Name：没有找到 WPS 表格的自动化接口（KET.Application）" 'Red'
        $AllOk = $false
        continue
    }
    $Pdf = [IO.Path]::ChangeExtension($Src, '.pdf')
    if (Test-Path -LiteralPath $Pdf) { Remove-Item -LiteralPath $Pdf -Force }
    $Kind = if ($IsSheet) { 'sheet' } else { 'doc' }
    $Job = Start-Job -ScriptBlock $Convert -ArgumentList $ProgId, $Kind, $Src, $Pdf, ($WasRunning.Count -gt 0)
    if (-not (Wait-Job -Job $Job -Timeout 120)) {
        Stop-Job -Job $Job
        Remove-Job -Job $Job -Force
        Say "    × $Name：120 秒内没有完成，可能被 WPS 的弹窗（登录、升级、提示等）挡住了。" 'Red'
        Say '      请看看任务栏或桌面上有没有 WPS 的窗口或提示，把它截图发给开发人员。' 'Yellow'
        $AllOk = $false
        continue
    }
    $R = Receive-Job -Job $Job
    Remove-Job -Job $Job -Force
    if ($R.Ok) {
        $Size = [math]::Round((Get-Item -LiteralPath $Pdf).Length / 1KB)
        Say "    √ $Name → PDF（$Size KB），用时 $($R.Seconds) 秒，方法 $($R.Method)，WPS $($R.Version)" 'Green'
    } else {
        $AllOk = $false
        Say "    × $Name：导出失败，用时 $($R.Seconds) 秒" 'Red'
    }
    foreach ($E in $R.Errors) { Say "      $E" 'Yellow' }
}

Say ''
if ($AllOk) {
    Say '检测通过：WPS 可以在后台把报告转成 PDF。' 'Green'
    Say '请打开文件夹里的 PDF 看看：页眉“第 N 页 共 M 页”是否正确、低应变报告的波形图是否清楚、封面下划线是否对齐。'
} else {
    Say '检测没有全部通过，请把这个窗口截图发给开发人员。' 'Red'
}
$Left = @(Get-Process -Name 'wps', 'et' -ErrorAction SilentlyContinue)
if ($WasRunning.Count -eq 0 -and $Left.Count -gt 0) {
    Say "提示：检测后仍有 WPS 进程在运行（$($Left.Name -join '、')），可以在任务管理器里结束它。" 'Yellow'
}
Finish
