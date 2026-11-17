<#
Downloads the pinned PostgreSQL 16 Windows x64 binaries and extracts bin, lib and share only.
Usage: fetch_postgres.ps1 [-OutDir installer\build\pgsql]
#>
param([string]$OutDir = (Join-Path $PSScriptRoot 'build\pgsql'))

$ErrorActionPreference = 'Stop'

# Pin: one exact version and its SHA-256 (hex). Update both together.
$PgVersion = '16.4-1'
$PgSha256  = '3508d8f085bc3980f38211a82e3f31e5fcae9952105d3dc2f8be67b64a822baa'   # SHA-256 of the zip (first GitHub Actions build, run 44017383867).
$PgUrl     = "https://get.enterprisedb.com/postgresql/postgresql-$PgVersion-windows-x64-binaries.zip"

$work = Join-Path ([IO.Path]::GetTempPath()) ("aegis-pg-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$zip = Join-Path $work 'pg.zip'
try {
    Write-Host "Downloading $PgUrl"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $PgUrl -OutFile $zip -UseBasicParsing
    $actual = (Get-FileHash -Algorithm SHA256 -Path $zip).Hash.ToLowerInvariant()
    if (-not $PgSha256) { throw "No SHA-256 pinned in fetch_postgres.ps1. Downloaded file hash: $actual" }
    if ($actual -ne $PgSha256.ToLowerInvariant()) {
        throw "SHA-256 mismatch for $PgUrl. Expected $PgSha256 but got $actual."
    }

    if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
    New-Item -ItemType Directory -Path $OutDir | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName -notmatch '^pgsql/(bin|lib|share)/' -or $entry.FullName.EndsWith('/')) { continue }
            $rel = $entry.FullName.Substring('pgsql/'.Length).Replace('/', '\')
            $target = Join-Path $OutDir $rel
            New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
        }
    } finally { $archive.Dispose() }
    if (-not (Test-Path (Join-Path $OutDir 'bin\postgres.exe'))) { throw 'bin\postgres.exe missing after extraction.' }
    Write-Host "PostgreSQL $PgVersion extracted to $OutDir"
} finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
