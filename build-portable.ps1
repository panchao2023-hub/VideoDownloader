param(
    [switch]$SkipZip,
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

Write-Host "Building the Windows portable application..."
$pyInstallerArgs = @(
    "--noconfirm"
    "--clean"
    "--windowed"
    "--onedir"
    "--name", "VideoDownloader"
    "--icon", (Join-Path $projectRoot "assets\app-icon.ico")
    "--distpath", $distRoot
    "--workpath", (Join-Path $projectRoot "build")
    "--specpath", (Join-Path $projectRoot ".packages")
    "--hidden-import", "PySide6.QtWebEngineCore"
    "--hidden-import", "PySide6.QtWebEngineWidgets"
    "--add-data", "$stagingRoot;tools"
    "--add-data", "$(Join-Path $projectRoot 'assets');assets"
    (Join-Path $projectRoot "app.py")
)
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
    $zipPath = Join-Path $releaseRoot "VideoDownloader-v$appVersion-win-x64.zip"
    if (Test-Path -LiteralPath $zipPath -PathType Leaf) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Compress-Archive -LiteralPath $portableDir -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host "Release archive: $zipPath"
}

Write-Host "Portable directory: $portableDir"
