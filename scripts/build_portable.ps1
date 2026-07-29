[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$distRoot = Join-Path $projectRoot "dist"
$packageRoot = Join-Path $distRoot "HM_BTN_Mod_Tool_GUI"
$workRoot = Join-Path $projectRoot "build\pyinstaller"
$specRoot = Join-Path $workRoot "specs"
$fontData = Join-Path $projectRoot "third_party\thaixfonts"
$versionInfo = Join-Path $workRoot "version_info.txt"
New-Item -ItemType Directory -Force -Path $distRoot, $workRoot, $specRoot | Out-Null

Push-Location $projectRoot
try {
    $toolVersion = (
        python -c "import sys; sys.path.insert(0, 'src'); from hm_btn_tool.profile import VERSION; print(VERSION)"
    ).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $toolVersion) {
        throw "Unable to read the tool version from package metadata"
    }
    python scripts\generate_version_info.py --output $versionInfo
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to generate Windows version metadata"
    }

    python -m PyInstaller `
        --noconfirm `
        --clean `
        --onedir `
        --windowed `
        --version-file $versionInfo `
        --name HM_BTN_Mod_Tool_GUI `
        --paths src `
        --add-data "$fontData;third_party/thaixfonts" `
        --collect-data pythainlp `
        --workpath (Join-Path $workRoot "gui") `
        --specpath $specRoot `
        --distpath $distRoot `
        launch_gui.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller GUI build failed with exit code $LASTEXITCODE"
    }

    python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --console `
        --version-file $versionInfo `
        --name hm-btn `
        --paths src `
        --workpath (Join-Path $workRoot "cli") `
        --specpath $specRoot `
        --distpath $packageRoot `
        launch_cli.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller CLI build failed with exit code $LASTEXITCODE"
    }

    Copy-Item -LiteralPath "README.md" -Destination $packageRoot -Force
    Copy-Item -LiteralPath "LICENSE" -Destination $packageRoot -Force
    Copy-Item -LiteralPath "THIRD_PARTY_NOTICES.md" -Destination $packageRoot -Force
    # A portable release contains no active project or assumed ROM path.
    # The GUI first-run setup creates a workspace selected by the user.
    New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "workspace") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $packageRoot "third_party") | Out-Null
    Copy-Item -LiteralPath "third_party\thaixfonts" -Destination (Join-Path $packageRoot "third_party") -Recurse -Force

    $archivePath = Join-Path $distRoot "HM_BTN_Mod_Tool_Windows_x64.zip"
    Compress-Archive -Path (Join-Path $packageRoot "*") -DestinationPath $archivePath -Force
    $guiPath = Join-Path $packageRoot "HM_BTN_Mod_Tool_GUI.exe"
    $guiVersion = (Get-Item -LiteralPath $guiPath).VersionInfo.ProductVersion
    if ($guiVersion -notmatch ([regex]::Escape($toolVersion))) {
        throw "Packaged GUI version verification failed: $guiVersion"
    }
    $cliVersion = & (Join-Path $packageRoot "hm-btn.exe") --version
    if ($LASTEXITCODE -ne 0 -or $cliVersion -notmatch ([regex]::Escape($toolVersion))) {
        throw "Packaged CLI version verification failed: $cliVersion"
    }
    Write-Host "Portable package: $packageRoot"
    Write-Host "Portable ZIP: $archivePath"
}
finally {
    Pop-Location
}
