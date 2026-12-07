# 用 WPS 把一份文档导出为 PDF（录入界面“在网页里预览”调用，reportgen/common/pdf_convert.py）。
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File wps_to_pdf.ps1 -Src <docx/xlsx> -Pdf <pdf> -Kind doc|sheet
# 调用 WPS 文字（KWps.Application）或 WPS 表格（KET.Application）的自动化接口，在后台打开文档（只读）、
# 导出 PDF、关闭文档。做法与 WPS预览检测.bat 相同（用户 2026-12-07 在办公室电脑上实测通过）。
# - 调用前 WPS 已经在运行（用户正开着 WPS）时：只关闭本脚本打开的文档，不关闭 WPS，也不隐藏它的窗口；
# - 没有在运行时：在后台启动 WPS，用完退出。
# 退出码：0 成功；2 没有找到 WPS 的自动化接口；3 导出失败（原因写在标准输出）。
# 本文件须保存为 UTF-8（带 BOM），Windows PowerShell 5.1 才能正确读取中文。
param(
    [Parameter(Mandatory = $true)][string]$Src,
    [Parameter(Mandatory = $true)][string]$Pdf,
    [ValidateSet('doc', 'sheet')][string]$Kind = 'doc'
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Ids = if ($Kind -eq 'sheet') { @('KET.Application', 'Et.Application') } else { @('KWps.Application', 'Wps.Application') }
$ProgId = $null
foreach ($Id in $Ids) { if ([Type]::GetTypeFromProgID($Id)) { $ProgId = $Id; break } }
if (-not $ProgId) {
    Write-Output "没有找到 WPS 的自动化接口（$($Ids -join '、')）"
    exit 2
}

$KeepRunning = @(Get-Process -Name 'wps', 'et', 'wpp' -ErrorAction SilentlyContinue).Count -gt 0
$App = $null
$Errors = @()
$Ok = $false
try {
    $App = New-Object -ComObject $ProgId
    if (-not $KeepRunning) { try { $App.Visible = $false } catch {} }
    try { $App.DisplayAlerts = 0 } catch {}
    if ($Kind -eq 'doc') {
        $Doc = $App.Documents.Open($Src, $false, $true)
        foreach ($Method in @('ExportAsFixedFormat', 'SaveAs2', 'SaveAs')) {
            try {
                if ($Method -eq 'ExportAsFixedFormat') { $Doc.ExportAsFixedFormat($Pdf, 17) }
                elseif ($Method -eq 'SaveAs2') { $Doc.SaveAs2($Pdf, 17) }
                else { $Doc.SaveAs($Pdf, 17) }
                if (Test-Path -LiteralPath $Pdf) { $Ok = $true; break }
            } catch { $Errors += "${Method}：$($_.Exception.Message)" }
        }
        try { $Doc.Close(0) } catch {}
    } else {
        $Book = $App.Workbooks.Open($Src, 0, $true)
        try {
            $Book.ExportAsFixedFormat(0, $Pdf)
            if (Test-Path -LiteralPath $Pdf) { $Ok = $true }
        } catch { $Errors += "ExportAsFixedFormat：$($_.Exception.Message)" }
        try { $Book.Close($false) } catch {}
    }
} catch {
    $Errors += $_.Exception.Message
} finally {
    if ($App -and -not $KeepRunning) { try { $App.Quit() } catch {} }
    if ($App) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($App) }
    [GC]::Collect()
}

if ($Ok) { exit 0 }
Write-Output ($Errors -join '；')
exit 3
