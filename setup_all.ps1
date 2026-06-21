$ErrorActionPreference = "Stop"

Write-Host "Installing main project dependencies..."
python -m pip install -r requirements.txt

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv..."
    python -m pip install uv
}

Write-Host "Installing MediaCrawler dependencies..."
Push-Location ".\content_crawling\media_crawler"
uv sync
uv run playwright install chromium
Pop-Location

Write-Host "Installing TrendRadar dependencies..."
Push-Location ".\trend_tracking\trend_radar"
uv sync
Pop-Location

Write-Host ""
Write-Host "Setup finished."
Write-Host "Next: run .\start.ps1 and open http://localhost:8010"
