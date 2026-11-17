<#
Builds the Windows installer for one firm.
Usage: installer\build.ps1 -Branding installer\branding\aegis-demo.json
Output: dist\<short_name>-Setup-<version>.exe
#>
param(
    [Parameter(Mandatory)][string]$Branding,
    [string]$Iscc = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

function Invoke-Checked([scriptblock]$Block) {
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "Command failed with exit code $LASTEXITCODE" }
}

$brandPath = (Resolve-Path $Branding).Path
$b = Get-Content -Raw -Encoding UTF8 $brandPath | ConvertFrom-Json
foreach ($f in 'app_name', 'short_name', 'publisher', 'icon', 'edition', 'app_id') {
    if (-not $b.$f) { throw "Branding file is missing '$f'." }
}
if ($b.short_name -notmatch '^[A-Za-z0-9_-]+$') { throw 'short_name may only contain letters, digits, - and _.' }
if ($b.edition -notin 'demo', 'live') { throw "edition must be 'demo' or 'live'." }
$appId = $b.app_id.Trim('{', '}')
if ($appId -notmatch '^[0-9A-Fa-f-]{36}$') { throw 'app_id must be a GUID.' }

$version = (Select-String -Path pyproject.toml -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$icon = Join-Path $root $b.icon

# 1. Icon: generated when the .ico is not committed (binary files are not kept in the repository).
if (-not (Test-Path $icon)) {
    Write-Host 'Generating icon'
    New-Item -ItemType Directory -Force -Path (Split-Path $icon) | Out-Null
    $py = @'
import struct, sys, zlib

def png(n):
    rows = b""
    for y in range(n):
        rows += b"\x00"
        for x in range(n):
            edge = min(x, y, n - 1 - x, n - 1 - y) < max(1, n // 8)
            rows += bytes((255, 255, 255, 255) if edge else (31, 78, 140, 255))
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))

sizes = [16, 32, 48, 64, 128, 256]
imgs = [png(s) for s in sizes]
out = struct.pack("<HHH", 0, 1, len(sizes))
off = 6 + 16 * len(sizes)
for s, d in zip(sizes, imgs):
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(d), off)
    off += len(d)
open(sys.argv[1], "wb").write(out + b"".join(imgs))
'@
    $tmp = Join-Path ([IO.Path]::GetTempPath()) 'aegis_make_icon.py'
    Set-Content -Path $tmp -Value $py -Encoding ASCII
    Invoke-Checked { python $tmp $icon }
}

# 2. Dependencies
Invoke-Checked { python -m pip install -r requirements.txt pyinstaller==6.11.1 }

# 3. PostgreSQL binaries
$pgDir = Join-Path $PSScriptRoot 'build\pgsql'
& (Join-Path $PSScriptRoot 'fetch_postgres.ps1') -OutDir $pgDir

# 4. Build info baked into the frozen app
$info = [ordered]@{ short_name = $b.short_name; edition = $b.edition; app_name = $b.app_name; version = $version }
[IO.File]::WriteAllText((Join-Path $PSScriptRoot '_build_info.json'), ($info | ConvertTo-Json),
    (New-Object Text.UTF8Encoding($false)))

# 4b. Branding bundle: the whole branding JSON as firm.json, with the logo file next to it
$bundle = Join-Path $PSScriptRoot 'branding\_bundle'
if (Test-Path $bundle) { Remove-Item -Recurse -Force $bundle }
New-Item -ItemType Directory -Force -Path $bundle | Out-Null
$firm = Get-Content -Raw -Encoding UTF8 $brandPath | ConvertFrom-Json
if ($firm.logo) {
    $logoSrc = Join-Path (Split-Path $brandPath -Parent) $firm.logo
    if (-not (Test-Path $logoSrc)) { $logoSrc = Join-Path $root $firm.logo }
    if (-not (Test-Path $logoSrc)) { throw "Logo file not found: $($firm.logo). Fix the 'logo' field in $brandPath." }
    $logoName = Split-Path $logoSrc -Leaf
    Copy-Item -LiteralPath $logoSrc -Destination (Join-Path $bundle $logoName)
    $firm.logo = $logoName
}
[IO.File]::WriteAllText((Join-Path $bundle 'firm.json'), ($firm | ConvertTo-Json -Depth 10),
    (New-Object Text.UTF8Encoding($false)))

# 5. PyInstaller
$env:AEGIS_BRANDING = $brandPath
$distRoot = Join-Path $PSScriptRoot 'build\dist'
Invoke-Checked {
    python -m PyInstaller --noconfirm --clean --distpath $distRoot `
        --workpath (Join-Path $PSScriptRoot 'build\work') (Join-Path $PSScriptRoot 'aegis.spec')
}

# 6. Inno Setup
if (-not $Iscc) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Iscc = $cmd.Source }
    else {
        $Iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
}
if (-not $Iscc) { throw 'ISCC.exe (Inno Setup 6) not found. Install it or pass -Iscc.' }
$dist = Join-Path $root 'dist'
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$appDir = Join-Path $distRoot $b.short_name
Invoke-Checked {
    & $Iscc "/DAppName=$($b.app_name)" "/DShortName=$($b.short_name)" "/DPublisher=$($b.publisher)" `
        "/DAppId=$appId" "/DAppVersion=$version" "/DIconFile=$icon" "/DAppDir=$appDir" "/DPgDir=$pgDir" `
        "/DOutputDir=$dist" (Join-Path $PSScriptRoot 'aegis.iss')
}
Write-Host "Built $dist\$($b.short_name)-Setup-$version.exe"
