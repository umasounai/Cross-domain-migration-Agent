$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$env:MEDIACRAWLER_DIR = Join-Path $root "third_party\MediaCrawler"
$env:TRENDRADAR_DIR = Join-Path $root "third_party\TrendRadar"

Write-Host "MEDIACRAWLER_DIR=$env:MEDIACRAWLER_DIR"
Write-Host "TRENDRADAR_DIR=$env:TRENDRADAR_DIR"
Write-Host "Starting local server: http://localhost:8010"

python server.py
