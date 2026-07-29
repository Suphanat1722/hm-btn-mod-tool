[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Archive
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$resolved = (Resolve-Path -LiteralPath $Archive).Path
$zip = [System.IO.Compression.ZipFile]::OpenRead($resolved)
try {
    $names = @($zip.Entries | ForEach-Object { $_.FullName })
    $required = @("HM_BTN_Mod_Tool_GUI.exe", "hm-btn.exe", "README.md", "LICENSE")
    foreach ($name in $required) {
        if (-not ($names | Where-Object { $_ -like "*$name" })) {
            throw "Release archive is missing $name"
        }
    }
    $blocked = @(
        $names | Where-Object {
            $_ -match '(?i)\.(bin|cue|iso|img|chd|xdelta)$' -or
            $_ -match '(?i)(translation_translated|hm-btn-project|build-report)'
        }
    )
    if ($blocked.Count -gt 0) {
        throw "Release contains blocked game/workspace files: $($blocked -join ', ')"
    }
}
finally {
    $zip.Dispose()
}

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $resolved).Hash.ToLower()
Write-Output "$hash  $([IO.Path]::GetFileName($resolved))"
