# 用 WPS 把一份文档导出为 PDF（录入界面“在网页里预览”调用，reportgen/common/pdf_convert.py）。
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File wps_to_pdf.ps1 -Src <docx/xlsx> -Pdf <pdf> -Kind doc|sheet
#       powershell -NoProfile -ExecutionPolicy Bypass -File wps_to_pdf.ps1 -Src <docx> -Kind notes
# -Kind notes（用户 2026-12-23）：不导出，只排版判断每段“（此页以下无正文）”留不留（reportgen/common/end_note.py），
#   输出两行：COUNT=这句话的段数，REMOVE=要删掉的序号（从 0 起，逗号分隔）。
# 调用 WPS 文字（KWps.Application）或 WPS 表格（KET.Application）的自动化接口，在后台打开文档（只读）、
# 导出 PDF、关闭文档。做法与 WPS预览检测.bat 相同（用户 2026-12-07 在办公室电脑上实测通过）。
# - 调用前 WPS 已经在运行（用户正开着 WPS）时：只关闭本脚本打开的文档，不关闭 WPS，也不隐藏它的窗口；
# - 没有在运行时：在后台启动 WPS，用完退出。
# 退出码：0 成功；2 没有找到 WPS 的自动化接口；3 导出失败（原因写在标准输出）。
# 本文件须保存为 UTF-8（带 BOM），Windows PowerShell 5.1 才能正确读取中文。
param(
    [Parameter(Mandatory = $true)][string]$Src,
    [string]$Pdf = '',
    [ValidateSet('doc', 'sheet', 'notes')][string]$Kind = 'doc'
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if ($Kind -ne 'notes' -and -not $Pdf) {
    Write-Output "没有指定 PDF 文件"
    exit 3
}

# ---------------------------------------------------------------- “（此页以下无正文）”留不留
# 规则见 reportgen/common/end_note.py：下面同一页还有内容 → 留；单独挤到新的一页 → 删；
# 这一行顶端到版心底部不足 $NoteLines 行（下面只剩一两行空白）→ 删；其余留。
$EndNote = '（此页以下无正文）'
$NoteLines = 2.5
$WdPage = 3   # wdActiveEndPageNumber
$WdTop = 6    # wdVerticalPositionRelativeToPage（磅）

function Get-Clean([string]$Text) { return ($Text -replace '[\s\u0007\u000b\u000c]', '') }

function Test-HasShape($Para) {
    try { return $Para.Range.InlineShapes.Count -gt 0 } catch { return $false }
}

function Measure-EndNotes($Doc) {
    try { $Doc.Repaginate() } catch {}
    $Paras = New-Object System.Collections.ArrayList
    foreach ($P in $Doc.Paragraphs) { [void]$Paras.Add($P) }
    $Texts = @(foreach ($P in $Paras) { Get-Clean $P.Range.Text })
    $Notes = @(for ($i = 0; $i -lt $Paras.Count; $i++) { if ($Texts[$i] -eq $EndNote) { $i } })
    $Remove = @()
    for ($j = 0; $j -lt $Notes.Count; $j++) {
        $i = $Notes[$j]
        $Note = $Paras[$i]
        $Page = $Note.Range.Information($WdPage)
        $Next = $null
        for ($k = $i + 1; $k -lt $Paras.Count; $k++) {
            if ($Texts[$k] -ne '' -or (Test-HasShape $Paras[$k])) { $Next = $Paras[$k]; break }
        }
        if ($Next -and $Next.Range.Information($WdPage) -eq $Page) { continue }
        $Prev = $null
        for ($k = $i - 1; $k -ge 0; $k--) {
            if ($Texts[$k] -ne '' -or (Test-HasShape $Paras[$k])) { $Prev = $Paras[$k]; break }
        }
        if ($Prev -and $Prev.Range.Information($WdPage) -lt $Page) { $Remove += $j; continue }
        $Top = [double]$Note.Range.Information($WdTop)
        $Setup = $Note.Range.PageSetup
        $Bottom = [double]$Setup.PageHeight - [double]$Setup.BottomMargin
        $Line = 12
        try { $Line = [Math]::Max([double]$Note.LineSpacing, 12) } catch {}
        if ($Top -gt 0 -and ($Bottom - $Top) -lt $NoteLines * $Line) { $Remove += $j }
    }
    return @{ Count = $Notes.Count; Remove = $Remove }
}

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
    if ($Kind -eq 'notes') {
        $Doc = $App.Documents.Open($Src, $false, $true)
        try {
            $Result = Measure-EndNotes $Doc
            Write-Output "COUNT=$($Result.Count)"
            Write-Output "REMOVE=$($Result.Remove -join ',')"
            $Ok = $true
        } catch { $Errors += "排版测量：$($_.Exception.Message)" }
        try { $Doc.Close(0) } catch {}
    } elseif ($Kind -eq 'doc') {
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
