"""知乎账号 / 单内容抓取服务。

复用项目内已就绪的 MediaCrawler 知乎爬虫（``--platform zhihu``），把抓取结果
映射成与 ``wechat_crawler.search_and_scrape_wechat`` 完全一致的返回契约，让第一步
账号风格提取可以平台无关地复用同一套十维度报告流程。
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from backend.settings import MEDIACRAWLER_DIR, ROOT_DIR

# 首跑需要扫码登录，给足等待时间；登录态会被 SAVE_LOGIN_STATE 复用。
ZHIHU_CRAWL_TIMEOUT = 600

# 内容类型 -> 报告里展示的中文形式
CONTENT_TYPE_LABEL = {
    "answer": "回答",
    "article": "文章",
    "zvideo": "视频",
    "video": "视频",
}


def _venv_python():
    candidates = [
        Path(ROOT_DIR) / ".venv" / "Scripts" / "python.exe",
        Path(ROOT_DIR) / ".venv" / "bin" / "python",
        Path(MEDIACRAWLER_DIR) / ".venv" / "Scripts" / "python.exe",
        Path(MEDIACRAWLER_DIR) / ".venv" / "bin" / "python",
    ]
    for item in candidates:
        if item.exists():
            return str(item)
    if shutil.which("uv") and (Path(MEDIACRAWLER_DIR) / "pyproject.toml").exists():
        return "uv"
    return sys.executable


def _zhihu_json_dir():
    return Path(MEDIACRAWLER_DIR) / "data" / "zhihu" / "json"


def _strip_html(text):
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _update_zhihu_config(creator_urls=None, specified_ids=None):
    """正则改写 zhihu_config.py 的 URL 列表（参照 skill_a_service._update_xhs_urls）。"""
    config_path = Path(MEDIACRAWLER_DIR) / "config" / "zhihu_config.py"
    config_text = config_path.read_text(encoding="utf-8")

    if creator_urls is not None:
        new_line = f"ZHIHU_CREATOR_URL_LIST = {json.dumps(creator_urls, ensure_ascii=False)}"
        config_text = re.sub(
            r"ZHIHU_CREATOR_URL_LIST\s*=\s*\[.*?\]",
            new_line,
            config_text,
            flags=re.DOTALL,
        )
    if specified_ids is not None:
        new_line = f"ZHIHU_SPECIFIED_ID_LIST = {json.dumps(specified_ids, ensure_ascii=False)}"
        config_text = re.sub(
            r"ZHIHU_SPECIFIED_ID_LIST\s*=\s*\[.*?\]",
            new_line,
            config_text,
            flags=re.DOTALL,
        )

    config_path.write_text(config_text, encoding="utf-8")


def _new_content_files(json_dir, before_files, start_ts):
    pattern = os.path.join(json_dir, "*_contents_*.json")
    all_files = sorted(glob.glob(pattern), key=os.path.getmtime)
    return [f for f in all_files if f not in before_files or os.path.getmtime(f) >= start_ts - 1]


def _run_zhihu_crawler(crawler_type, timeout=ZHIHU_CRAWL_TIMEOUT):
    json_dir = _zhihu_json_dir()
    # MediaCrawler 的 JSON store 会追加写入当天同名文件，先清掉旧的本类型结果，
    # 避免把历史数据混进本次抓取结果里。
    for stale in glob.glob(str(json_dir / f"{crawler_type}_*_*.json")):
        try:
            os.remove(stale)
        except OSError:
            pass
    before_files = set(glob.glob(str(json_dir / "*_contents_*.json")))
    start_ts = time.time()

    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"

    runner = _venv_python()
    cmd = (
        [runner, "run", "python", "main.py", "--platform", "zhihu", "--lt", "qrcode", "--type", crawler_type]
        if Path(runner).name.lower() == "uv.exe" or runner == "uv"
        else [runner, "main.py", "--platform", "zhihu", "--lt", "qrcode", "--type", crawler_type]
    )
    result = subprocess.run(
        cmd,
        cwd=MEDIACRAWLER_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        env=env,
        timeout=timeout,
    )
    files = _new_content_files(str(json_dir), before_files, start_ts)
    return files, result


def _load_contents(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else [data]


def _content_to_article(item):
    content_type = item.get("content_type", "")
    body = _strip_html(item.get("content_text") or item.get("desc") or "")
    title = (item.get("title") or "").strip()
    if not title:
        title = body.split("\n", 1)[0][:30] if body else "无标题"
    voteup = item.get("voteup_count")
    created = item.get("created_time") or 0
    try:
        publish_time = time.strftime("%Y-%m-%d", time.localtime(int(created))) if created else "知乎抓取"
    except (ValueError, OSError):
        publish_time = "知乎抓取"
    return {
        "title": title[:100],
        "author": item.get("user_nickname", ""),
        "content": body,
        "publish_time": publish_time,
        "format": CONTENT_TYPE_LABEL.get(content_type, "回答"),
        "likes": str(voteup) if voteup not in (None, "") else "未抓取",
        "url": item.get("content_url", ""),
    }


def _detect_crawl_target(query):
    """返回 (crawler_type, creator_url_or_id)。"""
    if "/people/" in query or "/org/" in query:
        return "creator", query
    content_markers = ("/question/", "/answer/", "zhuanlan.zhihu.com/p/", "/zvideo/", "/p/")
    if any(marker in query for marker in content_markers):
        return "detail", query
    # 裸 token / 关键字 -> 当作账号 url_token
    if query.startswith("http"):
        return "creator", query
    return "creator", f"https://www.zhihu.com/people/{query}"


def search_and_scrape_zhihu(query):
    """抓取知乎账号或单条内容，返回与微信公众号一致的结构。"""
    query = (query or "").strip().strip("\"'")
    if not query:
        return {"error": "查询参数不能为空"}
    if not Path(MEDIACRAWLER_DIR).exists():
        return {"error": f"MediaCrawler 目录不存在: {MEDIACRAWLER_DIR}"}

    crawler_type, target = _detect_crawl_target(query)
    try:
        if crawler_type == "creator":
            _update_zhihu_config(creator_urls=[target])
        else:
            _update_zhihu_config(specified_ids=[target])
        files, result = _run_zhihu_crawler(crawler_type)
    except subprocess.TimeoutExpired:
        return {"error": "知乎爬虫超时，请确认已在弹出的浏览器中完成扫码登录后重试。"}
    except Exception as e:  # noqa: BLE001 - 把任意失败转成前端可读错误
        return {"error": f"知乎爬虫启动失败: {e}"}

    if not files:
        tail = (result.stderr or result.stdout or "")[-300:]
        return {"error": f"知乎爬虫未生成数据，可能尚未登录或链接无效。{tail}"}

    contents = []
    for f in files:
        try:
            contents.extend(_load_contents(f))
        except (OSError, json.JSONDecodeError):
            continue

    articles = [
        _content_to_article(c)
        for c in contents
        if (c.get("content_text") or c.get("desc"))
    ][:12]
    if not articles:
        return {"error": "知乎爬虫有输出，但未解析到可用的标题/正文。"}

    author_name = ""
    for c in contents:
        if c.get("user_nickname"):
            author_name = c["user_nickname"]
            break

    combined_titles = []
    combined_posts = ""
    for idx, art in enumerate(articles):
        combined_titles.append(art["title"])
        combined_posts += f"【内容样本{idx + 1}】\n"
        combined_posts += f"标题：{art['title']}\n"
        combined_posts += f"发布时间：{art['publish_time']}\n"
        combined_posts += f"内容形式：{art['format']}\n"
        combined_posts += f"赞同数：{art['likes']}\n"
        combined_posts += f"正文：\n{art['content']}\n\n"

    profile_home_url = target if crawler_type == "creator" else ""

    return {
        "author": author_name or query,
        "titles": combined_titles,
        "posts": combined_posts.strip(),
        "articles": articles,
        "profile_home_url": profile_home_url,
    }
