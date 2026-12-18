param(
    [Parameter(Mandatory = $true)][string]$Tag,
    [string]$DistDir = "dist",
    [string]$OutDir = "release"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$OutDir = Join-Path $root $OutDir
if (Test-Path $OutDir) { Remove-Item $OutDir -Recurse -Force }
New-Item -ItemType Directory -Force $OutDir | Out-Null

$required = @(
    "dist\AchLocalizer\AchLocalizer.exe",
    "dist\achloc\achloc.exe",
    "dist\AchLocalizer-Guard\AchLocalizer-Guard.exe"
)
foreach ($item in $required) {
    if (-not (Test-Path $item)) { throw "Release artifact missing: $item" }
}

$assets = @()
function New-ReleaseZip([string]$Name, [string[]]$Paths) {
    $dest = Join-Path $OutDir $Name
    Compress-Archive -Path $Paths -DestinationPath $dest -CompressionLevel Optimal -Force
    if (-not (Test-Path $dest)) { throw "Failed to create $dest" }
    return $dest
}

$assets += New-ReleaseZip "achlocalizer-$Tag-windows-gui-x64.zip" @("dist\AchLocalizer\*", "README.md", "LICENSE")
$assets += New-ReleaseZip "achlocalizer-$Tag-windows-cli-x64.zip" @("dist\achloc\*", "README.md", "LICENSE")
$assets += New-ReleaseZip "achlocalizer-$Tag-windows-guard-x64.zip" @("dist\AchLocalizer-Guard\*", "README.md", "LICENSE")
$assets += New-ReleaseZip "achlocalizer-$Tag-docs-and-examples.zip" @(
    "README.md", "LICENSE", "CONTRIBUTING.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md",
    "docs", "examples"
)

$sums = Join-Path $OutDir "SHA256SUMS.txt"
$lines = foreach ($asset in ($assets | Sort-Object)) {
    $hash = (Get-FileHash $asset -Algorithm SHA256).Hash.ToLower()
    "{0}  {1}" -f $hash, (Split-Path -Leaf $asset)
}
$lines | Set-Content -Encoding ascii $sums
Write-Host "Release assets prepared in $OutDir :"
Get-ChildItem $OutDir | ForEach-Object { Write-Host ("  " + $_.Name + " (" + $_.Length + " bytes)") }
