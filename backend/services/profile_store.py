import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from backend.settings import STORAGE_DIR


def sanitize_filename(name, fallback):
    filename = "".join(c for c in str(name or "") if c.isalnum() or c in ("-", "_")).rstrip()
    return filename or fallback


def ensure_storage_dir():
    Path(STORAGE_DIR).mkdir(parents=True, exist_ok=True)


def readable_account_name(value, fallback="未命名"):
    text = str(value or "").strip()
    if not text:
        return fallback
    if re.match(r"^https?://", text, re.I):
        parsed = urlparse(text)
        parts = [p for p in parsed.path.split("/") if p]
        return (parts[-1] if parts else parsed.netloc.replace("www.", "")) or fallback
    return text


def save_profile(data):
    ensure_storage_dir()
    profile_id = data.get("id") or f"profile-{int(time.time() * 1000)}"
    filename = sanitize_filename(data.get("name", "untitled"), profile_id)
    filepath = Path(STORAGE_DIR) / f"{filename}.json"
    if filepath.exists():
        try:
            existing_id = json.loads(filepath.read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError):
            existing_id = None
        if existing_id != profile_id:
            filename = sanitize_filename(f"{filename}_{profile_id}", profile_id)
    data["id"] = profile_id
    data["filename"] = filename
    filepath = Path(STORAGE_DIR) / f"{filename}.json"
    with filepath.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return {"status": "success", "id": profile_id, "filename": filename}


def delete_profile(filename):
    if not filename:
        raise ValueError("文件名必填")
    filepath = Path(STORAGE_DIR) / f"{filename}.json"
    if not filepath.exists():
        return {"status": "error", "message": "未找到对应的文件"}, 404
    filepath.unlink()
    return {"status": "success"}, 200


def list_profiles():
    profiles = []
    if not Path(STORAGE_DIR).exists():
        return profiles
    for file in os.listdir(STORAGE_DIR):
        if not file.endswith(".json"):
            continue
        filepath = Path(STORAGE_DIR) / file
        try:
            with filepath.open("r", encoding="utf-8") as f:
                profile_data = json.load(f)
            profile_data["filename"] = os.path.splitext(file)[0]
            platform = report_platform(profile_data)
            profile_data["platform"] = platform
            authors = [item.get("author") for item in profile_data.get("articles", []) if isinstance(item, dict)]
            profile_data["name"] = account_project_name(platform, profile_data.get("name"), *authors, profile_data.get("niche"))
            profiles.append(profile_data)
        except Exception as e:
            print(f"Error parsing file {file}: {e}")
    return profiles


def parse_llm_json(text):
    if not isinstance(text, str):
        raise ValueError("模型 JSON 输出必须为文本")
    clean = text.strip().lstrip("\ufeff").strip()
    try:
        # A valid JSON content string may itself contain Markdown code fences.
        # Parse the complete envelope before looking for an outer code block.
        return json.loads(clean)
    except json.JSONDecodeError:
        pass
    try:
        value, end = json.JSONDecoder().raw_decode(clean)
        suffix = clean[end:].strip()
        closing = '}' if isinstance(value, dict) else ']' if isinstance(value, list) else None
        # Remove only redundant trailing closing delimiters after a complete
        # root value. Never invent missing fields, strings or an unfinished body.
        if closing and 0 < len(suffix) <= 4 and all(char == closing for char in suffix):
            return value
    except json.JSONDecodeError:
        pass
    if clean.startswith(("{", "[")):
        # Never salvage a nested example from an incomplete outer envelope.
        raise ValueError("模型 JSON 不完整或格式无效")
    candidates = []
    for match in re.finditer(r"^[ \t]*```(?:json)?[ \t]*\r?\n([\s\S]*?)^[ \t]*```[ \t]*\r?$", clean, re.I | re.M):
        try:
            candidates.append(json.loads(match[1].strip()))
        except json.JSONDecodeError:
            continue
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("模型输出不是唯一且完整的 JSON")


def platform_display_name(platform):
    return {
        "wechat": "微信公众号",
        "xiaohongshu": "小红书",
        "zhihu": "知乎",
        "manual": "手动导入",
    }.get(platform, platform)


def report_platform(report):
    if report.get("platform") in {"zhihu", "wechat", "xiaohongshu", "manual"}:
        return report["platform"]
    label = str(report.get("name", ""))
    source = str(report.get("searchName", ""))
    if "-知乎" in label or "zhihu.com" in source:
        return "zhihu"
    if "-微信公众号" in label or "mp.weixin.qq.com" in source:
        return "wechat"
    if "-小红书" in label or "xiaohongshu.com" in source:
        return "xiaohongshu"
    return "manual"


def account_project_name(platform, *candidates):
    platform_name = platform_display_name(platform)
    for candidate in candidates:
        name = str(candidate or "").strip()
        name = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", name)
        name = re.sub(r"-(知乎|微信公众号|小红书|手动导入)$", "", name).strip()
        if name and not re.match(r"^https?://", name, re.I) and not name.startswith("source:"):
            return f"{name[:80]}-{platform_name}"
    return f"未识别账号-{platform_name}"


def build_extracted_profile(metadata, parsed_profile):
    platform = metadata.get("platform", "wechat")
    if metadata.get("mode", "manual") == "search":
        authors = [article.get("author") for article in metadata.get("articles", [])]
        name = account_project_name(platform, *authors, metadata.get("niche"))
    else:
        name = account_project_name(platform, metadata.get("niche"), str(parsed_profile.get("positioning", ""))[:10])
    filename = sanitize_filename(name, f"profile-{int(time.time() * 1000)}")
    return {
        "id": f"profile-{int(time.time() * 1000)}",
        "name": name,
        "platform": platform,
        "niche": metadata.get("niche", ""),
        "posts": metadata.get("posts", ""),
        "searchName": metadata.get("searchName", ""),
        "articles": metadata.get("articles", []),
        "profile": parsed_profile,
        "updatedAt": int(time.time() * 1000),
        "filename": filename,
    }
