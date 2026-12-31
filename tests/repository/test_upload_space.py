"""Space boundaries and previous-output inventory use local PowerShell fixtures."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PS = shutil.which("powershell.exe") or shutil.which("pwsh")
if not PS:
    raise SystemExit("PowerShell is required for upload-space regression checks")

body = r'''
function Must([bool]$Good, [string]$Name) {
    if (!$Good) { throw "FAILED: $Name" }
}
$records = @{}
$i = 1
foreach ($name in 'Droidian ZIP','Volla ZIP','userdata.img','boot.img','vendor_boot.img','vendor.img') {
    $records[$name] = @{bytes=[long]$i}; $i++
}
$need = Get-UploadRequirement $records 10
Must ($need -eq (256MB + 41)) 'complete peak counts the tree and its bundle, both downloads, all images and reserve'
Must ((Get-UploadRequirement $records 0 -ImagesOnly) -eq (256MB + 18)) 'expansion excludes archives already occupying disk'
function Get-AvailableBytes([string]$Path) { return $script:free }
foreach ($script:free in ([long]$need, [long]($need + 1))) {
    Assert-UploadSpace $PWD $need
}
foreach ($script:free in ([long]($need - 1), $null, 'invalid', [long]-1)) {
    $failed = $false
    try { Assert-UploadSpace $PWD $need } catch { $failed = $true }
    Must $failed 'low/unknown/invalid free space refused'
}
function Get-AvailableBytes([string]$Path) { throw 'unreadable volume' }
$failed = $false
try { Assert-UploadSpace $PWD $need } catch { $failed = $true }
Must $failed 'failed free-space query refused'

$root = Join-Path $PWD 'inventory'
[void][IO.Directory]::CreateDirectory($root)
$empty = Get-PreviousOutputs $root
Must ($empty.Count -eq 0 -and $empty.Bytes -eq 0) 'empty inventory'
foreach ($name in '.upload-previous-a','.upload-previous-b','.upload-work-active','.upload','unrelated') {
    $directory = Join-Path $root $name
    [void][IO.Directory]::CreateDirectory($directory)
    [IO.File]::WriteAllBytes((Join-Path $directory 'data'), [byte[]](1,2,3))
}
[void][IO.Directory]::CreateDirectory((Join-Path $root '.upload-previous-a/nested'))
[IO.File]::WriteAllBytes((Join-Path $root '.upload-previous-a/nested/data'), [byte[]](1,2))
$before = Get-PreviousOutputs $root
Must ($before.Count -eq 2 -and $before.Bytes -eq 8 -and $before.Incomplete -eq 0) 'only prior outputs counted'
function Get-ChildItem {
    [CmdletBinding()]param([string]$LiteralPath,[switch]$Force)
    if ($LiteralPath -like '*previous-a/nested' -or $LiteralPath -like '*previous-a\nested') {
        throw 'unreadable fixture directory'
    }
    Microsoft.PowerShell.Management\Get-ChildItem -LiteralPath $LiteralPath -Force:$Force -ErrorAction Stop
}
$partial = Get-PreviousOutputs $root
Must ($partial.Count -eq 2 -and $partial.Bytes -eq 6 -and $partial.Incomplete -eq 1) 'unreadable subtree explicitly counted'
Remove-Item Function:\Get-ChildItem
Must ([IO.File]::ReadAllBytes((Join-Path $root '.upload-previous-a/nested/data')).Length -eq 2) 'inventory preserves prior bytes'
Write-Output 'Upload capacity boundaries and prior-output inventory passed'
'''
with tempfile.TemporaryDirectory(prefix=".upload-space-", dir=ROOT) as folder:
    script = Path(folder) / "check.ps1"
    functions = (ROOT / "Prepare-Upload.ps1").read_text(encoding="utf-8").split("$outputPath =", 1)[0]
    script.write_text(functions + "\n" + body, encoding="utf-8")
    result = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-Command", "& './check.ps1'"],
                            cwd=folder, capture_output=True, timeout=40)
    log = (result.stdout + result.stderr).decode(errors="replace")
    if result.returncode:
        raise SystemExit(log)
    print(log.strip().splitlines()[-1])
