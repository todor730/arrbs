param(
    [Parameter(Mandatory = $true)]
    [string]$WinbetUrl,

    [Parameter(Mandatory = $true)]
    [string]$SportmarketUrl,

    [string]$SportmarketHtUrl,
    [string]$SportmarketCornersUrl,
    [double]$RefreshSeconds = 15,
    [string]$LogLevel = "INFO",
    [string]$WinbetExecutablePath
)

$python = "C:\Users\Todor\AppData\Local\Programs\Python\Python314\python.exe"
$workdir = "D:\Mashine Learning\arbitrage"

if (-not $WinbetExecutablePath) {
    $edgeCandidates = @(
        "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    )
    $WinbetExecutablePath = $edgeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

$arguments = @(
    "cli.py",
    "dashboard",
    "--winbet-url", $WinbetUrl,
    "--sportmarket-url", $SportmarketUrl,
    "--refresh-seconds", [string]$RefreshSeconds,
    "--log-level", $LogLevel
)

if ($WinbetExecutablePath) {
    $arguments += @("--executable-path-a", $WinbetExecutablePath)
}

if ($SportmarketHtUrl) {
    $arguments += @("--sportmarket-ht-url", $SportmarketHtUrl)
}

if ($SportmarketCornersUrl) {
    $arguments += @("--sportmarket-corners-url", $SportmarketCornersUrl)
}

$renderedArguments = $arguments | ForEach-Object {
    if ($_ -match '[\s&?=]') {
        '"' + ($_ -replace '"', '\"') + '"'
    } else {
        $_
    }
}

Start-Process -FilePath $python -ArgumentList ($renderedArguments -join ' ') -WorkingDirectory $workdir
