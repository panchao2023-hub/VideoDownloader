param(
    [switch]$SkipZip,
    [switch]$BuildInstaller,
    [string]$CertificateThumbprint = ""
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$stagingRoot = Join-Path $projectRoot ".packages\portable-tools"
$distRoot = Join-Path $projectRoot "dist"
$releaseRoot = Join-Path $projectRoot "release"

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw ".venv was not found. Run: py -m venv .venv"
}

$appVersion = (& $python -c "from video_downloader import __version__; print(__version__)").Trim()
if ($appVersion -notmatch '^\d+\.\d+\.\d+$') {
    throw "Application version is invalid: $appVersion"
}

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Build dependencies are missing. Install requirements-dev.txt first."
}

New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null
New-Item -ItemType Directory -Path $distRoot -Force | Out-Null

function Resolve-ToolPath {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$ProjectCandidate
    )

    if (Test-Path -LiteralPath $ProjectCandidate -PathType Leaf) {
        return (Resolve-Path -LiteralPath $ProjectCandidate).Path
    }

    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $command) {
        throw "$Name was not found. Put it in tools or install it on PATH."
    }

    $item = Get-Item -LiteralPath $command.Source
    if ($item.LinkType -and $item.Target) {
        return [string]$item.Target[0]
    }
    return $item.FullName
}

$ytDlpTarget = Join-Path $stagingRoot "yt-dlp.exe"
$projectYtDlp = Join-Path $projectRoot "tools\yt-dlp.exe"
if (Test-Path -LiteralPath $projectYtDlp -PathType Leaf) {
    Copy-Item -LiteralPath $projectYtDlp -Destination $ytDlpTarget -Force
} else {
    Write-Host "Downloading the official yt-dlp Windows executable..."
    $ytDlpTemp = "$ytDlpTarget.tmp"
    $checksumTemp = Join-Path $stagingRoot "SHA2-256SUMS.tmp"
    try {
        Invoke-WebRequest -Uri "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe" -OutFile $ytDlpTemp
        Invoke-WebRequest -Uri "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS" -OutFile $checksumTemp
        $checksumLine = Get-Content -LiteralPath $checksumTemp | Where-Object {
            $_ -match '^[0-9a-fA-F]{64}\s+\*?yt-dlp\.exe$'
        } | Select-Object -First 1
        if (-not $checksumLine) {
            throw "The official checksum list does not contain yt-dlp.exe."
        }
        $expectedHash = ($checksumLine -split '\s+')[0].ToUpperInvariant()
        $actualHash = (Get-FileHash -LiteralPath $ytDlpTemp -Algorithm SHA256).Hash.ToUpperInvariant()
        if ($actualHash -ne $expectedHash) {
            throw "The downloaded yt-dlp.exe failed SHA-256 verification."
        }
        Move-Item -LiteralPath $ytDlpTemp -Destination $ytDlpTarget -Force
    } finally {
        Remove-Item -LiteralPath $ytDlpTemp -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $checksumTemp -Force -ErrorAction SilentlyContinue
    }
}

$ffmpegSource = Resolve-ToolPath -Name "ffmpeg.exe" -ProjectCandidate (Join-Path $projectRoot "tools\ffmpeg.exe")
$ffprobeSource = Resolve-ToolPath -Name "ffprobe.exe" -ProjectCandidate (Join-Path $projectRoot "tools\ffprobe.exe")
Copy-Item -LiteralPath $ffmpegSource -Destination (Join-Path $stagingRoot "ffmpeg.exe") -Force
Copy-Item -LiteralPath $ffprobeSource -Destination (Join-Path $stagingRoot "ffprobe.exe") -Force

$denoSource = Resolve-ToolPath -Name "deno.exe" -ProjectCandidate (Join-Path $projectRoot "tools\deno.exe")
Copy-Item -LiteralPath $denoSource -Destination (Join-Path $stagingRoot "deno.exe") -Force

$versionParts = $appVersion.Split('.')
$major = [int]$versionParts[0]
$minor = [int]$versionParts[1]
$patch = [int]$versionParts[2]
$versionFile = Join-Path $projectRoot ".packages\file_version_info.txt"
$versionInfoContent = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($major, $minor, $patch, 0),
    prodvers=($major, $minor, $patch, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '080404B0',
          [
            StringStruct('CompanyName', 'LocalVideoTools'),
            StringStruct('FileDescription', 'VideoDownloader 桌面视频下载器'),
            StringStruct('FileVersion', '$appVersion.0'),
            StringStruct('InternalName', 'VideoDownloader'),
            StringStruct('LegalCopyright', 'Copyright (c) LocalVideoTools. MIT License.'),
            StringStruct('OriginalFilename', 'VideoDownloader.exe'),
            StringStruct('ProductName', 'VideoDownloader'),
            StringStruct('ProductVersion', '$appVersion')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"@
[System.IO.File]::WriteAllText($versionFile, $versionInfoContent, [System.Text.UTF8Encoding]::new($false))

$excludedModules = @(
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtSvgWidgets",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "tkinter",
    "unittest"
)

Write-Host "Building the Windows portable application..."
$pyInstallerArgs = @(
    "--noconfirm"
    "--clean"
    "--windowed"
    "--onedir"
    "--name", "VideoDownloader"
    "--icon", (Join-Path $projectRoot "assets\app-icon.ico")
    "--version-file", $versionFile
    "--distpath", $distRoot
    "--workpath", (Join-Path $projectRoot "build")
    "--specpath", (Join-Path $projectRoot ".packages")
    "--hidden-import", "PySide6.QtWebEngineCore"
    "--hidden-import", "PySide6.QtWebEngineWidgets"
    "--add-data", "$stagingRoot;tools"
    "--add-data", "$(Join-Path $projectRoot 'assets');assets"
)
foreach ($mod in $excludedModules) {
    $pyInstallerArgs += @("--exclude-module", $mod)
}
$pyInstallerArgs += (Join-Path $projectRoot "app.py")

& $python -m PyInstaller @pyInstallerArgs

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$portableDir = Join-Path $distRoot "VideoDownloader"
if (-not (Test-Path -LiteralPath (Join-Path $portableDir "VideoDownloader.exe") -PathType Leaf)) {
    throw "VideoDownloader.exe was not found after the build."
}

if ($CertificateThumbprint) {
    $signTool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if (-not $signTool) {
        $kitsRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
        if (Test-Path -LiteralPath $kitsRoot -PathType Container) {
            $signTool = Get-ChildItem -LiteralPath $kitsRoot -Recurse -Filter signtool.exe |
                Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } |
                Sort-Object FullName -Descending |
                Select-Object -First 1
        }
    }
    if (-not $signTool) {
        throw "signtool.exe was not found. Install the Windows SDK before signing."
    }
    $signToolPath = if ($signTool.Source) { $signTool.Source } else { $signTool.FullName }
    $applicationExe = Join-Path $portableDir "VideoDownloader.exe"
    & $signToolPath sign /sha1 $CertificateThumbprint /fd SHA256 /tr "http://timestamp.digicert.com" /td SHA256 $applicationExe
    if ($LASTEXITCODE -ne 0) {
        throw "Code signing failed."
    }
    & $signToolPath verify /pa $applicationExe
    if ($LASTEXITCODE -ne 0) {
        throw "Code signature verification failed."
    }
}
Copy-Item -LiteralPath (Join-Path $projectRoot "PORTABLE_README.txt") -Destination $portableDir -Force
Copy-Item -LiteralPath (Join-Path $projectRoot "THIRD_PARTY_NOTICES.md") -Destination $portableDir -Force

if (-not $SkipZip) {
    New-Item -ItemType Directory -Path $releaseRoot -Force | Out-Null
    $zipName = "VideoDownloader-v$appVersion-win-x64.zip"
    $zipPath = Join-Path $releaseRoot $zipName
    if (Test-Path -LiteralPath $zipPath -PathType Leaf) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Compress-Archive -LiteralPath $portableDir -DestinationPath $zipPath -CompressionLevel Optimal
    $zipHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $sumsPath = Join-Path $releaseRoot "SHA256SUMS"
    [System.IO.File]::WriteAllText($sumsPath, "$zipHash  $zipName`n", [System.Text.UTF8Encoding]::new($false))
    Write-Host "Release archive: $zipPath"
    Write-Host "SHA256SUMS: $sumsPath"
}

if ($BuildInstaller) {
    $iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if (-not $iscc) {
        $defaultIscc = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
        if (Test-Path -LiteralPath $defaultIscc -PathType Leaf) {
            $iscc = Get-Item -LiteralPath $defaultIscc
        }
    }
    if (-not $iscc) {
        throw "ISCC.exe (Inno Setup 6) was not found. Install Inno Setup or omit -BuildInstaller."
    }
    $isccPath = if ($iscc.Source) { $iscc.Source } else { $iscc.FullName }
    & $isccPath "/DMyAppVersion=$appVersion" (Join-Path $projectRoot "installer.iss")
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup installer build failed."
    }
}

Write-Host "Portable directory: $portableDir"
