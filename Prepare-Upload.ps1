#Requires -Version 5.1
# Prepare the files for the phone's Download folder on the PC.
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -AssemblyName System.IO.Compression

function Copy-WorkingTree([string]$Root, [string]$Destination, [switch]$MeasureOnly) {
    # Read NUL-delimited UTF-8 directly, including on Windows PowerShell 5.1.
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = 'git'
    $info.WorkingDirectory = $Root
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.StandardOutputEncoding = [Text.UTF8Encoding]::new($false, $true)
    $info.Arguments = 'ls-files -z --cached --others --exclude-standard'
    $git = [Diagnostics.Process]::Start($info)
    try {
        $listing = $git.StandardOutput.ReadToEnd()
        $git.WaitForExit()
        if ($git.ExitCode -ne 0) { throw 'Cannot list the Git working tree.' }
    } finally { $git.Dispose() }

    [decimal]$bytes = 0
    foreach ($name in $listing.Split([char]0)) {
        if (!$name -or $name -match '(^|/)\.git(ignore|attributes|modules)?(/|$)' -or
            $name -match '(^|/)(x23-)?backup\.tar\.gz(/|$)|\.img$') { continue }
        if ($Root -eq $PSScriptRoot -and $name -ne 'install-droidian.sh' -and
            $name -notmatch '^(tools|drivers|firmware|system)(/|$)') { continue }
        $name = $name.TrimEnd('/')
        if ($name -match '(^|/)\.\.?(/|$)|[:\\]|^/') { throw "Invalid Git path: $name" }
        $source = $Root
        foreach ($part in $name.Split('/')) {
            $source = [IO.Path]::Combine($source, $part)
            if (![IO.File]::Exists($source) -and ![IO.Directory]::Exists($source)) { break }
            if ([IO.File]::GetAttributes($source) -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing to follow a link: $name"
            }
        }
        $target = [IO.Path]::Combine($Destination, $name)
        if ([IO.Directory]::Exists($source)) {
            if (!(Test-Path -LiteralPath (Join-Path $source '.git'))) { throw "Expected a file: $name" }
            $bytes += Copy-WorkingTree $source $target -MeasureOnly:$MeasureOnly
            continue
        }
        if (![IO.File]::Exists($source)) { continue } # deleted in the working tree
        $bytes += (Get-Item -LiteralPath $source).Length
        if (!$MeasureOnly) {
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
            [IO.File]::Copy($source, $target)
        }
    }
    if ($bytes -gt [long]::MaxValue) { throw 'Working tree size exceeds the supported range.' }
    return [long]$bytes
}

function Write-DkitBundle([string]$Payload, [string]$Destination) {
    $installer = 'install-droidian.sh'
    $source = Join-Path $Payload $installer
    if (![IO.File]::Exists($source)) { throw 'Missing installer in the Git working tree.' }
    if (![IO.File]::Exists((Join-Path $Payload 'tools/install.sh'))) { throw 'Missing tools/install.sh in the Git working tree.' }

    $directories = @(Get-ChildItem -LiteralPath $Payload -Directory | Select-Object -ExpandProperty Name)
    $archive = Join-Path $Destination 'dkit.tar.gz'
    $format = @('--format=ustar')
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        $format += @('--options', 'hdrcharset=UTF-8') # Windows tar uses the current code page by default.
    }
    & tar @format -czf $archive -C $Payload -- @directories
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create dkit.tar.gz.' }

    [long]$space = 0
    foreach ($item in Get-ChildItem -LiteralPath $Payload -Recurse -Force) {
        if ($item.FullName -eq $source) { continue }
        $space += 8KB # Allow for ext4 block rounding and directory overhead on the phone.
        if (!$item.PSIsContainer) { $space += $item.Length }
    }
    $hash = Get-Sha256 $archive
    $scriptText = [IO.File]::ReadAllText($source)
    if ([regex]::Matches($scriptText, '(?m)^DKIT_SHA256=""$').Count -ne 1 -or
        [regex]::Matches($scriptText, '(?m)^DKIT_SPACE=0$').Count -ne 1) {
        throw 'Missing dkit bundle placeholders in the installer.'
    }
    $scriptText = $scriptText -replace '(?m)^DKIT_SHA256=""$', ('DKIT_SHA256="' + $hash + '"')
    $scriptText = $scriptText -replace '(?m)^DKIT_SPACE=0$', "DKIT_SPACE=$space"
    [IO.File]::WriteAllText((Join-Path $Destination $installer), $scriptText, [Text.UTF8Encoding]::new($false))
}

function Get-AvailableBytes([string]$Path) {
    $volume = [IO.DriveInfo]::new([IO.Path]::GetPathRoot([IO.Path]::GetFullPath($Path)))
    if (!$volume.IsReady) { throw 'The destination volume is not ready.' }
    return $volume.AvailableFreeSpace
}

function Get-UploadRequirement($Records, [long]$TreeBytes, [switch]$ImagesOnly) {
    [decimal]$required = 256MB # Additional reserve for metadata and filesystem overhead.
    foreach ($name in 'userdata.img', 'boot.img', 'vendor_boot.img', 'vendor.img') {
        $required += $Records[$name].bytes
    }
    if (!$ImagesOnly) {
        $required += 2 * [decimal]$TreeBytes + [decimal]$Records['Droidian ZIP'].bytes + $Records['Volla ZIP'].bytes
    }
    if ($required -gt [long]::MaxValue) { throw 'Required space exceeds the supported range.' }
    return [long]$required
}

function Assert-UploadSpace([string]$Path, [long]$Required) {
    try { $available = Get-AvailableBytes $Path }
    catch { throw "Cannot determine destination free space: $($_.Exception.Message)" }
    if (($available -isnot [long] -and $available -isnot [int]) -or $available -lt 0) {
        throw 'Cannot determine destination free space.'
    }
    Write-Host "Destination space: $Required additional bytes required; $available bytes available."
    if ($available -lt $Required) { throw "Insufficient destination space: need $Required bytes, have $available." }
}

function Get-PreviousOutputs([string]$Root) {
    [long]$bytes = 0; $count = 0; $incomplete = 0; $links = 0
    foreach ($item in Get-ChildItem -LiteralPath $Root -Force) {
        if (!$item.PSIsContainer -or $item.Name -notlike '.upload-previous-*') { continue }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { $links++; continue }
        $count++
        $pending = New-Object 'System.Collections.Generic.Stack[string]'
        $pending.Push($item.FullName)
        while ($pending.Count) {
            try { $children = @(Get-ChildItem -LiteralPath $pending.Pop() -Force -ErrorAction Stop) }
            catch { $incomplete++; continue }
            foreach ($child in $children) {
                if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) { $links++; continue }
                if ($child.PSIsContainer) { $pending.Push($child.FullName) }
                else { $bytes += $child.Length }
            }
        }
    }
    return [pscustomobject]@{ Count=$count; Bytes=$bytes; Incomplete=$incomplete; LinksSkipped=$links }
}

function Read-Downloads([string]$Guide) {
    # Use the same URLs and checksums as the manual procedure.
    $files = @{}
    $urls = @{}
    foreach ($line in Get-Content -LiteralPath $Guide -Encoding UTF8) {
        if ($line -match '\((https://(github\.com|volla\.tech)/[^)]+\.zip)\)') {
            $urls.Add($Matches[2], $Matches[1])
        }
        if ($line -match '^\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*`([a-f0-9]{64})`\s*\|') {
            $files.Add($Matches[1], @{ bytes = [long]$Matches[2]; sha256 = $Matches[3] })
        }
    }
    foreach ($key in 'Droidian ZIP', 'Volla ZIP', 'userdata.img', 'boot.img', 'vendor_boot.img', 'vendor.img') {
        if (!$files.ContainsKey($key)) { throw "Missing checksum in README.md: $key" }
    }
    if (!$urls['github.com'] -or !$urls['volla.tech']) { throw 'Missing ZIP link in README.md' }
    $files['Droidian ZIP'].url = $urls['github.com']
    $files['Volla ZIP'].url = $urls['volla.tech']
    return $files
}

function Get-Sha256([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

function Assert-File([string]$Path, $Record) {
    if ((Get-Item -LiteralPath $Path).Length -ne $Record.bytes) { throw "Wrong size: $Path" }
    if ((Get-Sha256 $Path) -ne $Record.sha256) { throw "SHA-256 mismatch: $Path" }
}

function Save-Archive([string]$Path, $Record) {
    Write-Host "Downloading $($Record.url)"
    & curl.exe --silent --show-error --fail --location --proto '=https' --max-filesize $Record.bytes --output $Path $Record.url
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $($Record.url)" }
    Assert-File $Path $Record
}

function Get-ZipEntry($Archive, [string]$Name) {
    $entries = @($Archive.Entries | Where-Object { $_.FullName -ceq $Name })
    if ($entries.Count -ne 1) { throw "Expected one ZIP entry: $Name" }
    return $entries[0]
}

function Write-VendorImage([IO.BinaryReader]$Reader, [IO.Stream]$Output, [long]$Length) {
    # Android sparse v1. Expand only [1 MiB, 931 MiB) of this pinned super.img.
    if ($Reader.ReadUInt32() -ne 0xED26FF3AL -or $Reader.ReadUInt16() -ne 1) {
        throw 'Invalid Android sparse header in super.img'
    }
    [void]$Reader.ReadUInt16()
    if ($Reader.ReadUInt16() -ne 28 -or $Reader.ReadUInt16() -ne 12) {
        throw 'Unexpected sparse header size'
    }
    [long]$block = $Reader.ReadUInt32()
    [long]$capacity = $block * $Reader.ReadUInt32()
    $chunks = $Reader.ReadUInt32()
    [void]$Reader.ReadUInt32()
    $end = 1MB + $Length
    if ($block -ne 4096 -or $capacity -lt $end) { throw 'Invalid super.img geometry' }

    $buffer = [byte[]]::new(1MB)
    [long]$position = 0
    for ($i = 0; $i -lt $chunks -and $position -lt $end; $i++) {
        $kind = $Reader.ReadUInt16()
        [void]$Reader.ReadUInt16()
        $size = $block * $Reader.ReadUInt32()
        $payload = [long]$Reader.ReadUInt32() - 12
        if ($position + $size -gt $capacity) { throw 'Sparse chunk exceeds super.img' }
        switch ($kind) {
            0xCAC1 { if ($payload -ne $size) { throw 'Invalid raw chunk' } }
            0xCAC2 {
                if ($payload -ne 4) { throw 'Invalid fill chunk' }
                $pattern = [BitConverter]::GetBytes($Reader.ReadUInt32())
                [Array]::Copy($pattern, $buffer, 4)
                for ($n = 4; $n -lt $buffer.Length; $n *= 2) {
                    [Array]::Copy($buffer, 0, $buffer, $n, $n)
                }
            }
            0xCAC3 {
                if ($payload -ne 0) { throw 'Invalid skip chunk' }
                [Array]::Clear($buffer, 0, $buffer.Length)
            }
            0xCAC4 {
                if ($payload -ne 4 -or $size -ne 0) { throw 'Invalid CRC chunk' }
                [void]$Reader.ReadUInt32()
            }
            default { throw "Unknown sparse chunk: $kind" }
        }
        $limit = [Math]::Min($position + $size, $end)
        while ($position -lt $limit) {
            $count = [int][Math]::Min([long]$buffer.Length, ($limit - $position))
            if ($kind -eq 0xCAC1) {
                $count = $Reader.Read($buffer, 0, $count)
                if (!$count) { throw 'Truncated raw chunk' }
            }
            $skip = [int][Math]::Min([long]$count, [Math]::Max([long]0, (1MB - $position)))
            if ($skip -lt $count) { $Output.Write($buffer, $skip, ($count - $skip)) }
            $position += $count
        }
    }
    if ($position -ne $end) { throw 'Incomplete vendor partition' }
}

function Expand-Images([string]$Work, [string]$Destination, $Images) {
    $archive = [IO.Compression.ZipFile]::OpenRead((Join-Path $Work 'droidian.zip'))
    try {
        foreach ($name in 'userdata.img', 'boot.img', 'vendor_boot.img') {
            Write-Host "Extracting $name"
            $entry = Get-ZipEntry $archive "data/$name"
            if ($entry.Length -ne $Images.$name.bytes) { throw "Wrong ZIP entry size: $name" }
            $target = Join-Path $Destination $name
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target)
            Assert-File $target $Images.$name
        }
    } finally { $archive.Dispose() }

    Write-Host 'Extracting vendor.img from super.img'
    $archive = [IO.Compression.ZipFile]::OpenRead((Join-Path $Work 'volla.zip'))
    try {
        $entry = Get-ZipEntry $archive 'super.img'
        $target = Join-Path $Destination 'vendor.img'
        $reader = [IO.BinaryReader]::new($entry.Open())
        try {
            $stream = [IO.File]::Create($target)
            try { Write-VendorImage $reader $stream $Images.'vendor.img'.bytes }
            finally { $stream.Dispose() }
        } finally { $reader.Dispose() }
        Assert-File $target $Images.'vendor.img'
    } finally { $archive.Dispose() }
}

$outputPath = Join-Path $PSScriptRoot '.upload'
$id = [guid]::NewGuid().ToString('N')
$work = Join-Path $PSScriptRoot ".upload-work-$id"
$stage = Join-Path $work 'new'
$payload = Join-Path $work 'payload'
$previous = Join-Path $PSScriptRoot ".upload-previous-$id"
if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot '.git'))) { throw 'Run from a Git checkout.' }
if (Test-Path -LiteralPath $outputPath) {
    $item = Get-Item -LiteralPath $outputPath -Force
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw '.upload must be a regular directory.'
    }
}
$prior = Get-PreviousOutputs $PSScriptRoot
Write-Host "Previous outputs: $($prior.Count) directories, $($prior.Bytes) logical bytes; $($prior.Incomplete) unreadable directories, $($prior.LinksSkipped) links skipped. They will be retained."
$records = Read-Downloads (Join-Path $PSScriptRoot 'README.md')
$treeBytes = Copy-WorkingTree $PSScriptRoot $payload -MeasureOnly
Assert-UploadSpace $PSScriptRoot (Get-UploadRequirement $records $treeBytes)
[void](New-Item -ItemType Directory -Path $work)
try {
    [void][IO.Directory]::CreateDirectory($stage)
    [void](Copy-WorkingTree $PSScriptRoot $payload)
    Write-DkitBundle $payload $stage
    Save-Archive (Join-Path $work 'droidian.zip') $records['Droidian ZIP']
    Save-Archive (Join-Path $work 'volla.zip') $records['Volla ZIP']
    Assert-UploadSpace $work (Get-UploadRequirement $records 0 -ImagesOnly)
    Expand-Images $work $stage $records

    if ([IO.Directory]::Exists($outputPath)) {
        [IO.Directory]::Move($outputPath, $previous)
        Write-Host "Previous upload folder preserved at $previous"
    }
    try { [IO.Directory]::Move($stage, $outputPath) }
    catch {
        if ([IO.Directory]::Exists($previous)) { [IO.Directory]::Move($previous, $outputPath) }
        throw
    }
    Write-Host "Ready. Copy the files inside $outputPath directly into Download on the phone."
} finally {
    Remove-Item -LiteralPath $work -Recurse -Force
}
