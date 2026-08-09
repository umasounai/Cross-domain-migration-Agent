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
            profiles.append(profile_data)
        except Exception as e:
            print(f"Error parsing file {file}: {e}")
    return profiles


def parse_llm_json(text):
    clean = (text or "").strip()
    if "```json" in clean:
        clean = clean.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in clean:
        clean = clean.split("```", 1)[1].split("```", 1)[0].strip()
    return json.loads(clean)


def platform_display_name(platform):
    return {
        "wechat": "微信公众号",
        "xiaohongshu": "小红书",
        "zhihu": "知乎",
    }.get(platform, platform)


def build_extracted_profile(metadata, parsed_profile):
    date_str = time.strftime("%Y-%m-%d")
    platform = metadata.get("platform", "wechat")
    platform_name = platform_display_name(platform)
    if metadata.get("mode", "manual") == "search":
        account_name = (
            metadata.get("niche", "").strip()
            or readable_account_name(metadata.get("searchName", ""))
        )
    else:
        account_name = (
            metadata.get("niche", "").strip()
            or str(parsed_profile.get("positioning", ""))[:10]
            or "未命名"
        )
    account_name = readable_account_name(account_name, "未命名")
    name = f"{account_name}-{platform_name}-{date_str}"
    filename = sanitize_filename(name, f"profile-{int(time.time() * 1000)}")
    return {
        "id": f"profile-{int(time.time() * 1000)}",
        "name": name,
        "niche": metadata.get("niche", ""),
        "posts": metadata.get("posts", ""),
        "searchName": metadata.get("searchName", ""),
        "articles": metadata.get("articles", []),
        "profile": parsed_profile,
        "updatedAt": int(time.time() * 1000),
        "filename": filename,
    }
