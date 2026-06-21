import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT_DIR
STORAGE_DIR = ROOT_DIR / "style_extraction"
PORT = 8010


def resolve_external_dir(env_name, local_relative, windows_fallback=""):
    candidates = [
        os.getenv(env_name, ""),
        str(ROOT_DIR / local_relative),
        windows_fallback,
    ]
    for item in candidates:
        if item and Path(item).exists():
            return str(Path(item).resolve())
    return str(ROOT_DIR / local_relative)


MEDIACRAWLER_DIR = resolve_external_dir(
    "MEDIACRAWLER_DIR",
    "content_crawling/media_crawler",
    r"C:\Users\wangzhe\Desktop\钉子\MediaCrawler-main\MediaCrawler-main",
)
TRENDRADAR_DIR = resolve_external_dir(
    "TRENDRADAR_DIR",
    "trend_tracking/trend_radar",
    r"C:\Users\wangzhe\Desktop\钉子\MyTrendRadar-master\MyTrendRadar-master",
)
