import glob
import json
import os
import re
import sqlite3
import subprocess
import time
import html
import urllib.parse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
PIPELINE_VERSION = "2026-06-15-skill-a-merged-account-crawler"


def _resolve_external_dir(env_name, local_relative, windows_fallback):
    candidates = [
        os.getenv(env_name, ""),
        str(BASE_DIR / local_relative),
        windows_fallback,
    ]
    for item in candidates:
        if item and Path(item).exists():
            return str(Path(item).resolve())
    return candidates[-1]


MEDIACRAWLER_DIR = _resolve_external_dir(
    "MEDIACRAWLER_DIR",
    "third_party/MediaCrawler",
    r"C:\Users\wangzhe\Desktop\钉子\MediaCrawler-main\MediaCrawler-main",
)
TRENDRADAR_DIR = _resolve_external_dir(
    "TRENDRADAR_DIR",
    "third_party/TrendRadar",
    r"C:\Users\wangzhe\Desktop\钉子\MyTrendRadar-master\MyTrendRadar-master",
)

CRAWLER_FALLBACK_TEXT = """
别再只收藏攻略了。真正影响结果的不是你看了多少篇爆款，而是有没有先拆清楚它的钩子、情绪推进和行动路径。
一篇好内容通常先点破读者的具体焦虑，再给一个低门槛方案，最后用清单感和结果感推动收藏或评论。
""".strip()


class SkillAService:
    def __init__(self, config=None):
        self.config = config or {}
        self.logs = []
        self.viral_comments_text = ""
        self.source_info = {
            "viral": {},
            "creator": {},
            "trends": {},
        }

    def log(self, message):
        self.logs.append(str(message))

    def clean_text(self, raw_text):
        if not raw_text:
            return ""
        text = str(raw_text).replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"https?://\S+|www\.\S+", "", text)
        text = re.sub(r"小红书号[:：]?\s*\S+", "", text)
        text = re.sub(r"复制链接|展开全文|收起|来自小红书|笔记灵感", "", text)
        text = re.sub(r"[#@][\w\u4e00-\u9fff_-]+", "", text)
        text = re.sub(r"[\U0001F300-\U0001FAFF\U00002700-\U000027BF]+", "", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    def _extract_json(self, text):
        clean = (text or "").strip()
        if "```json" in clean:
            clean = clean.split("```json", 1)[1].split("```", 1)[0].strip()
        elif "```" in clean:
            clean = clean.split("```", 1)[1].split("```", 1)[0].strip()
        try:
            return json.loads(clean)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", clean, flags=re.DOTALL)
            if not match:
                raise
            return json.loads(match.group(0))

    def _call_llm_json(self, prompt, system_prompt=None):
        provider = self.config.get("provider", "mock")
        model = (self.config.get("modelName") or "").strip()
        key = (self.config.get("apiKey") or "").strip()
        base_url = (self.config.get("baseUrl") or "").strip()

        if provider == "mock":
            return self._mock_json(prompt)
        if not key:
            raise ValueError("当前模型配置缺少 API Key，无法运行 Skill A。")

        if not model:
            model = {
                "deepseek": "deepseek-chat",
                "openai": "gpt-4o-mini",
                "gemini": "gemini-2.5-flash",
                "anthropic": "claude-3-5-sonnet-latest",
            }.get(provider, "")

        system_prompt = system_prompt or (
            "你是严格的 JSON 输出器。只输出合法 JSON，不输出 Markdown，"
            "不要解释，不要在 JSON 前后添加任何文字。"
        )

        if provider == "gemini":
            clean_url = base_url.rstrip("/") if base_url else "https://generativelanguage.googleapis.com"
            endpoint = f"{clean_url}/v1beta/models/{model}:generateContent?key={key}"
            payload = {"contents": [{"parts": [{"text": f"{system_prompt}\n\n{prompt}"}]}]}
            headers = {"Content-Type": "application/json"}
        elif provider in ("openai", "deepseek", "custom"):
            if provider == "custom":
                endpoint = base_url
            else:
                endpoint = "https://api.deepseek.com/chat/completions" if provider == "deepseek" else "https://api.openai.com/v1/chat/completions"
                if base_url:
                    clean_url = base_url.rstrip("/")
                    endpoint = clean_url if clean_url.endswith("/chat/completions") else (
                        f"{clean_url}/v1/chat/completions" if provider == "openai" else f"{clean_url}/chat/completions"
                    )
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.45,
            }
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        elif provider == "anthropic":
            endpoint = base_url or "https://api.anthropic.com/v1/messages"
            payload = {
                "model": model,
                "max_tokens": 4000,
                "system": system_prompt,
                "messages": [{"role": "user", "content": prompt}],
            }
            headers = {
                "content-type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            }
        else:
            raise ValueError(f"不支持的模型提供商: {provider}")

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            raise RuntimeError(body)

        if provider == "gemini":
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        elif provider in ("openai", "deepseek", "custom"):
            text = data["choices"][0]["message"]["content"]
        else:
            text = data["content"][0]["text"]
        return self._extract_json(text)

    def _fallback_persona(self, target_domain, desired_tone=""):
        target_domain = self.clean_text(target_domain) or "目标赛道"
        tone = self.clean_text(desired_tone) or "真诚、具体、有过来人视角"
        return {
            "domain": target_domain,
            "positioning": f"围绕{target_domain}提供具体经验和实用建议的内容创作者",
            "audience_pain_points": ["信息太散，不知道怎么判断", "担心踩坑", "想要可直接执行的建议"],
            "tone": tone,
            "structure_fingerprint": {
                "title_patterns": ["明确场景 + 结果承诺", "避坑提醒 + 具体对象"],
                "opening_hooks": ["指出常见误区", "直接抛出读者关心的问题"],
                "paragraph_rhythm": "短段落推进，每段只讲一个判断，尽量用具体场景和动作替代空话",
                "body_logic": ["点出问题", "解释原因", "给出具体建议", "提醒避坑"],
                "evidence_style": "用真实体验、路线/清单/步骤、对比和细节支撑观点",
                "emotion_curve": "共情焦虑 -> 具体拆解 -> 给出路径 -> 鼓励行动",
                "cta_style": "引导收藏、评论补充需求或按清单行动",
            },
            "writing_rules": ["不要空泛口号", "每段尽量有具体信息", "热点不合适就不硬蹭"],
            "content_boundaries": ["不编造事实", "不做无依据承诺", "不制造夸张焦虑"],
        }

    def _mock_json(self, prompt):
        target_match = re.search(r"【目标赛道】\s*(.*?)\n", prompt or "")
        target_domain = self.clean_text(target_match.group(1)) if target_match else ""
        if not target_domain:
            domain_match = re.search(r'"domain"\s*:\s*"([^"]+)"', prompt or "")
            target_domain = self.clean_text(domain_match.group(1)) if domain_match else ""
        if not target_domain:
            positioning_match = re.search(r"围绕(.+?)提供", prompt or "")
            target_domain = self.clean_text(positioning_match.group(1)) if positioning_match else ""
        target_domain = target_domain or "目标赛道"
        if "账号风格指纹分析师" in prompt:
            return self._fallback_persona(target_domain)
        if "爆款解剖师" in prompt:
            return {
                "one_sentence_summary": "原文用强结果承诺包装一个低门槛行动方案。",
                "hook": "用强提醒和结果承诺在前 3 秒抓住注意力。",
                "core_conflict": "读者想改变现状，但缺少简单可执行路径。",
                "emotional_arc": ["被点醒", "看到简单方案", "产生可复制感", "想收藏行动"],
                "body_structure": ["痛点开场", "抛出解决方案", "拆步骤/材料", "强化效果"],
                "viral_devices": ["强承诺", "低门槛", "步骤感", "收藏驱动"],
                "reusable_formula": "别再{错误做法}，用{低门槛方案}完成{具体步骤}，得到{可感知结果}。",
                "call_to_action": "通过清单感和结果感促使收藏。",
                "imitation_constraints": ["保留结果承诺和步骤感", "不要照搬原行业表达"],
            }
        return {
            "topic_options": [
                {
                    "title_idea": f"别再盲目收藏攻略了，{target_domain}先看这条避坑路线",
                    "target_reader": f"正在了解{target_domain}，但不知道从哪里下手的人",
                    "migration_logic": "保留原爆款的低门槛步骤感，替换成目标赛道里的真实决策路径。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "从常见误区切入，给出清单、顺序、预算/时间/行动建议。",
                    "risk_note": "不要编造未经验证的信息，避免过度承诺。",
                },
                {
                    "title_idea": f"{target_domain}真正容易踩坑的不是贵，而是顺序错了",
                    "target_reader": f"准备投入时间或金钱体验{target_domain}的人",
                    "migration_logic": "保留反差提醒和步骤拆解感，把材料步骤换成决策步骤。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "拆成先判断适不适合、再选路线、再避坑、最后行动四段。",
                    "risk_note": "不要把个人体验包装成绝对标准。",
                },
                {
                    "title_idea": f"第一次做{target_domain}，照这个清单准备会稳很多",
                    "target_reader": f"第一次尝试{target_domain}，希望少踩坑的新手",
                    "migration_logic": "沿用原文的低门槛行动承诺，转成目标赛道的新手准备清单。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "用准备前、进行中、结束后三个阶段给具体建议。",
                    "risk_note": "避免制造万能模板感，保留因人而异的提醒。",
                },
            ]
        }

    def _update_xhs_urls(self, urls):
        config_path = Path(MEDIACRAWLER_DIR) / "config" / "xhs_config.py"
        config_text = config_path.read_text(encoding="utf-8")
        url_list = json.dumps([self._normalize_xhs_note_url(url) for url in urls], ensure_ascii=False)
        new_line = f"XHS_SPECIFIED_NOTE_URL_LIST = {url_list}"
        if re.search(r"XHS_SPECIFIED_NOTE_URL_LIST\s*=\s*\[.*?\]", config_text, flags=re.DOTALL):
            config_text = re.sub(
                r"XHS_SPECIFIED_NOTE_URL_LIST\s*=\s*\[.*?\]",
                new_line,
                config_text,
                flags=re.DOTALL,
            )
        else:
            config_text += "\n" + new_line + "\n"
        config_path.write_text(config_text, encoding="utf-8")

    def _normalize_xhs_note_url(self, url):
        raw = str(url or "").strip().strip("\"'")
        if "xsec_token=" in raw:
            return raw
        match = re.search(r"/explore/([0-9A-Za-z]+)", raw)
        if not match:
            return raw
        return f"https://www.xiaohongshu.com/explore/{match.group(1)}?xsec_source=pc_user"

    def _set_xhs_comment_config(self, enabled=False, max_count=10):
        config_path = Path(MEDIACRAWLER_DIR) / "config" / "base_config.py"
        if not config_path.exists():
            return
        config_text = config_path.read_text(encoding="utf-8")
        replacements = {
            r"ENABLE_GET_COMMENTS\s*=\s*(True|False)": f"ENABLE_GET_COMMENTS = {bool(enabled)}",
            r"CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES\s*=\s*\d+": f"CRAWLER_MAX_COMMENTS_COUNT_SINGLENOTES = {int(max(1, min(max_count, 20)))}",
            r"ENABLE_GET_SUB_COMMENTS\s*=\s*(True|False)": "ENABLE_GET_SUB_COMMENTS = False",
        }
        for pattern, value in replacements.items():
            config_text = re.sub(pattern, value, config_text)
        config_path.write_text(config_text, encoding="utf-8")

    def _run_mediacrawler_detail(self, urls, timeout=210, fetch_comments=False, comment_limit=10):
        if not Path(MEDIACRAWLER_DIR).exists():
            raise FileNotFoundError(f"MediaCrawler 目录不存在: {MEDIACRAWLER_DIR}")
        self._update_xhs_urls(urls)
        self._set_xhs_comment_config(enabled=fetch_comments, max_count=comment_limit)
        json_dir = Path(MEDIACRAWLER_DIR) / "data" / "xhs" / "json"
        before_files = set(glob.glob(str(json_dir / "*_contents_*.json")))
        before_comment_files = set(glob.glob(str(json_dir / "*_comments_*.json")))
        start_ts = time.time()
        env = os.environ.copy()
        env["MPLBACKEND"] = "Agg"
        env["PYTHONIOENCODING"] = "utf-8"
        cmd = [
            "uv", "run", "main.py",
            "--platform", "xhs",
            "--lt", "qrcode",
            "--type", "detail",
            "--specified_id", ",".join([self._normalize_xhs_note_url(url) for url in urls]),
            "--get_comment", "true" if fetch_comments else "false",
            "--max_concurrency_num", "1",
        ]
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
        if result.returncode != 0:
            self.log(f"MediaCrawler 返回非 0 状态，将尝试读取本次新结果。错误片段: {result.stderr[-260:]}")
        files = self._new_content_files(str(json_dir), before_files, start_ts)
        if not files:
            raise FileNotFoundError("本次 MediaCrawler 没有生成新的 contents JSON。")
        comment_files = self._new_content_files(str(json_dir), before_comment_files, start_ts, pattern="*_comments_*.json")
        return files, comment_files

    def fetch_viral_source(self, post_url=None, manual_viral_text="", fetch_comments=False, comment_limit=10):
        manual_viral_text = self.clean_text(manual_viral_text)
        self.viral_comments_text = ""
        if not post_url:
            self.log("未提供爆款链接，使用手动爆款文本。")
            self.source_info["viral"] = {
                "mode": "manual",
                "url": "",
                "contentLength": len(manual_viral_text or CRAWLER_FALLBACK_TEXT),
                "commentEnabled": False,
                "commentCount": 0,
            }
            return manual_viral_text or CRAWLER_FALLBACK_TEXT

        self.log(f"正在由 MediaCrawler 拉取爆款: {post_url}")
        try:
            files, comment_files = self._run_mediacrawler_detail(
                [post_url],
                timeout=230,
                fetch_comments=bool(fetch_comments),
                comment_limit=comment_limit,
            )
            notes = self._load_notes(files[-1])
            note = self._select_note_for_url(notes, post_url)
            text = self._note_to_text(note, prefix_title="【源爆款标题】", prefix_body="【源爆款正文】")
            if not text:
                raise ValueError("MediaCrawler 输出存在，但标题/正文为空。")
            note_id = str(note.get("note_id") or note.get("id") or self._extract_xhs_note_id(post_url))
            comments = self._load_comment_samples(comment_files, limit=comment_limit, note_id=note_id) if fetch_comments else []
            if comments:
                self.viral_comments_text = "\n".join([f"- {item}" for item in comments])
                self.log(f"MediaCrawler 爆款一级评论读取成功: {len(comments)} 条。")
            elif fetch_comments:
                self.log("已启用评论抓取，但没有读取到当前 note_id 对应的评论；已忽略其他笔记评论，避免错配。")
            self.log("MediaCrawler 爆款原文读取成功。")
            self.source_info["viral"] = {
                "mode": "mediacrawler",
                "url": post_url,
                "contentLength": len(text),
                "jsonFile": str(files[-1]),
                "noteId": note_id,
                "commentEnabled": bool(fetch_comments),
                "commentCount": len(comments),
                "commentFile": str(comment_files[-1]) if comment_files else "",
            }
            return text
        except Exception as e:
            crawler_error = str(e)
            self.log(f"MediaCrawler 爆款抓取失败，尝试从帖子页面可见文本提取: {crawler_error}")
            try:
                visible_text = self._extract_single_note_visible_text(post_url)
                if visible_text:
                    self.log("帖子页面可见文本读取成功。")
                    self.source_info["viral"] = {
                        "mode": "visible_note_page",
                        "url": post_url,
                        "contentLength": len(visible_text),
                        "error": crawler_error,
                        "commentEnabled": bool(fetch_comments),
                        "commentCount": 0,
                    }
                    return visible_text
            except Exception as visible_error:
                self.log(f"帖子页面可见文本提取失败: {visible_error}")

            cached_note = self._find_cached_note_by_url(post_url)
            if cached_note:
                note, cache_file = cached_note
                text = self._note_to_text(note, prefix_title="【源爆款标题】", prefix_body="【源爆款正文】")
                if text:
                    self.log(f"本次抓取失败，但命中同 note_id 历史缓存: {Path(cache_file).name}")
                    self.source_info["viral"] = {
                        "mode": "mediacrawler_cache",
                        "url": post_url,
                        "contentLength": len(text),
                        "jsonFile": str(cache_file),
                        "error": crawler_error,
                        "commentEnabled": bool(fetch_comments),
                        "commentCount": 0,
                    }
                    return text

            self.log(f"MediaCrawler 爆款抓取失败，使用兜底文本: {crawler_error}")
            self.source_info["viral"] = {
                "mode": "fallback",
                "url": post_url,
                "contentLength": len(manual_viral_text or CRAWLER_FALLBACK_TEXT),
                "error": crawler_error,
                "commentEnabled": bool(fetch_comments),
                "commentCount": 0,
            }
            return manual_viral_text or CRAWLER_FALLBACK_TEXT

    def _extract_xhs_note_id(self, url):
        match = re.search(r"/explore/([0-9A-Za-z]+)", str(url or ""))
        return match.group(1) if match else ""

    def _select_note_for_url(self, notes, url):
        note_id = self._extract_xhs_note_id(url)
        note = self._find_note_in_list_by_id(notes, note_id)
        if note:
            return note
        if not notes:
            raise ValueError("MediaCrawler 输出为空。")
        self.log("MediaCrawler 输出未找到同 note_id 条目，暂用文件第一条。")
        return notes[0]

    def _find_note_in_list_by_id(self, notes, note_id):
        note_id = str(note_id or "")
        if not note_id:
            return None
        for note in notes or []:
            item_id = str(note.get("note_id") or note.get("id") or "")
            if item_id == note_id:
                return note
        return None

    def _find_cached_note_by_url(self, url):
        note_id = self._extract_xhs_note_id(url)
        if not note_id:
            return None
        json_dir = Path(MEDIACRAWLER_DIR) / "data" / "xhs" / "json"
        files = sorted(glob.glob(str(json_dir / "*_contents_*.json")), key=os.path.getmtime, reverse=True)
        for file_path in files:
            try:
                for note in self._load_notes(file_path):
                    item_id = str(note.get("note_id") or note.get("id") or "")
                    if item_id == note_id:
                        return note, file_path
            except Exception:
                continue
        return None

    def fetch_creator_style_samples(self, creator_url="", max_notes=3, manual_history=""):
        manual_history = self.clean_text(manual_history)
        creator_url = str(creator_url or "").strip().strip("\"'")
        max_notes = max(1, min(int(max_notes or 2), 2))
        if not creator_url:
            self.log("未提供账号主页链接，使用手动账号历史。")
            self.source_info["creator"] = {
                "mode": "manual",
                "url": "",
                "sampleCount": 1 if manual_history else 0,
                "contentLength": len(manual_history),
            }
            return manual_history

        self.log(f"正在从账号主页少量提取风格样本，最多 {max_notes} 篇。")
        self.log("如果弹出小红书登录页，请先在浏览器里扫码/登录；系统会等待最多 3 分钟。")
        try:
            samples = self._extract_profile_post_text_samples(creator_url, max_notes)
            if samples:
                self.log(f"账号主页帖子正文读取成功: {len(samples)} 篇。")
                self.source_info["creator"] = {
                    "mode": "profile_post_details",
                    "url": creator_url,
                    "sampleCount": len(samples),
                    "contentLength": sum(len(s) for s in samples),
                    "detailCount": len(samples),
                    "titleCount": 0,
                }
                return "\n\n".join(samples)
        except Exception as e:
            crawler_error = str(e)
        if manual_history:
            self.log(f"账号主页正文提取失败，使用手动账号历史: {crawler_error}")
        else:
            self.log(f"账号主页正文提取失败，未使用标题兜底；建议粘贴 1-3 篇账号代表作: {crawler_error}")
        self.source_info["creator"] = {
            "mode": "fallback" if manual_history else "profile_body_failed",
            "url": creator_url,
            "sampleCount": 1 if manual_history else 0,
            "contentLength": len(manual_history),
            "detailCount": 0,
            "titleCount": 0,
            "error": crawler_error,
        }
        return manual_history

    def _extract_profile_note_links(self, creator_url, max_notes):
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()
async def wait_login_if_needed(page, target_url):
    login_keywords = ["手机号登录", "登录后推荐", "获取验证码", "微信扫码", "扫码登录", "用户协议", "隐私政策"]
    saw_login = False
    for _ in range(36):
        try:
            body = await page.locator("body").inner_text(timeout=3000)
        except Exception:
            body = ""
        if not any(word in body for word in login_keywords):
            if saw_login:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(5000)
            return
        saw_login = True
        print("__XHS_WAIT_LOGIN__检测到小红书登录页，请在浏览器里扫码/登录；本脚本最多等待 3 分钟。")
        await page.wait_for_timeout(5000)
    raise RuntimeError("等待小红书登录超时，请登录后重新点击提取。")
async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(8000)
        await wait_login_if_needed(page, creator_url)

        links = []
        card_locator = page.locator('section.note-item, .note-item, [class*=note-item]')
        try:
            count = await card_locator.count()
        except Exception:
            count = 0

        # 点击主页卡片能拿到带 xsec_token 的真实详情 URL；隐藏 href 通常没有 token。
        # 账号正文提取控制在 2-3 篇，演示时更稳，也避免主页抓取过重。
        click_limit = min(count, max_notes * 3, 8)
        for idx in range(click_limit):
            if len(links) >= max_notes:
                break
            try:
                card = card_locator.nth(idx)
                await card.scroll_into_view_if_needed(timeout=3000)
                await page.wait_for_timeout(500)
                await card.click(timeout=6000)
                await page.wait_for_timeout(5000)
                current_url = page.url
                if "/explore/" in current_url and current_url not in links:
                    links.append(current_url)
                await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(2500)
            except Exception:
                try:
                    await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
                    await page.wait_for_timeout(2000)
                except Exception:
                    pass

        if len(links) < max_notes:
            for _ in range(4):
                await page.mouse.wheel(0, 900)
                await page.wait_for_timeout(600)
            fallback_links = await page.evaluate('''(maxNotes) => {{
            const parseHeat = (s) => {{
                if (!s) return 0;
                const n = parseFloat(String(s).replace(/[^\\d.]/g, "")) || 0;
                if (String(s).includes("万")) return Math.round(n * 10000);
                if (String(s).includes("千")) return Math.round(n * 1000);
                return Math.round(n);
            }};
            const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a.cover[href]'));
            const cards = anchors.map(a => {{
                const parts = [a.innerText || ""];
                if (a.parentElement) parts.push(a.parentElement.innerText || "");
                if (a.parentElement && a.parentElement.parentElement) parts.push(a.parentElement.parentElement.innerText || "");
                const text = parts.sort((x, y) => y.length - x.length)[0] || "";
                const heatText = text.match(/[\\d.]+\\s*[万千]?/g)?.slice(-1)?.[0] || "";
                return {{url: a.href || "", heat: parseHeat(heatText), text}};
            }}).filter(x => x.url.includes('/explore/'));
            const seen = new Set();
            return cards
                .sort((a, b) => (b.heat || 0) - (a.heat || 0))
                .filter(x => {{
                    if (seen.has(x.url)) return false;
                    seen.add(x.url);
                    return true;
                }})
                .slice(0, maxNotes)
                .map(x => x.url);
            }}''', max_notes)
            for url in fallback_links:
                if url not in links:
                    links.append(url)
                if len(links) >= max_notes:
                    break
        await ctx.close()
        print("__XHS_PROFILE_LINKS__" + json.dumps(links, ensure_ascii=False))
asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            ["uv", "run", "python", "-c", script],
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=300,
        )
        marker = "__XHS_PROFILE_LINKS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从主页提取到帖子链接。错误片段: {result.stderr[-260:]}")
        return json.loads(marker_line[len(marker):])[:max_notes]

    def _extract_profile_clicked_detail_samples(self, creator_url, max_notes=3):
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()
async def wait_login_if_needed(page, target_url):
    login_keywords = ["手机号登录", "登录后推荐", "获取验证码", "微信扫码", "扫码登录", "用户协议", "隐私政策"]
    saw_login = False
    for _ in range(36):
        try:
            body = await page.locator("body").inner_text(timeout=3000)
        except Exception:
            body = ""
        if not any(word in body for word in login_keywords):
            if saw_login:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(5000)
            return
        saw_login = True
        print("__XHS_WAIT_LOGIN__检测到小红书登录页，请在浏览器里扫码/登录；本脚本最多等待 3 分钟。")
        await page.wait_for_timeout(5000)
    raise RuntimeError("等待小红书登录超时，请登录后重新点击提取。")
async def main():
    results = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1440, "height": 980}},
        )
        page = await ctx.new_page()
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(8000)
        await wait_login_if_needed(page, creator_url)
        card_locator = page.locator('section.note-item, .note-item, [class*=note-item]')
        try:
            count = await card_locator.count()
        except Exception:
            count = 0

        selectors = [
            "#detail-title",
            ".title",
            ".note-content",
            ".desc",
            ".content",
            "[class*=note-content]",
            "[class*=desc]",
        ]
        for idx in range(min(count, max_notes + 3, 8)):
            if len(results) >= max_notes:
                break
            try:
                card = card_locator.nth(idx)
                await card.scroll_into_view_if_needed(timeout=3000)
                await page.wait_for_timeout(300)
                await card.click(timeout=6000)
                await page.wait_for_timeout(4500)
                parts = []
                for selector in selectors:
                    try:
                        texts = await page.locator(selector).all_inner_texts(timeout=1600)
                        parts.extend(texts)
                    except Exception:
                        pass
                body = await page.locator("body").inner_text(timeout=10000)
                results.append({{
                    "url": page.url,
                    "title": await page.title(),
                    "parts": parts,
                    "body": body,
                }})
            except Exception as exc:
                results.append({{"url": page.url, "title": "", "parts": [], "body": "", "error": str(exc)}})
            finally:
                try:
                    await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
                    await page.wait_for_timeout(1200)
                except Exception:
                    pass
        await ctx.close()
    print("__XHS_PROFILE_CLICKED_DETAILS__" + json.dumps(results, ensure_ascii=False))
asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            ["uv", "run", "python", "-c", script],
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=300,
        )
        marker = "__XHS_PROFILE_CLICKED_DETAILS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"主页帖子点击正文读取失败。错误片段: {result.stderr[-260:]}")

        samples = []
        seen = set()
        for item in json.loads(marker_line[len(marker):]):
            candidate = "\n".join([x for x in item.get("parts", []) if str(x).strip()])
            text = self._clean_visible_xhs_text(candidate, max_chars=1800)
            if not text:
                text = self._clean_visible_xhs_text(item.get("body", ""), max_chars=1800)
            key = self._profile_visible_sample_key(text, item.get("url") or "")
            if not text or key in seen:
                continue
            seen.add(key)
            samples.append(f"【账号主页帖子样本{len(samples) + 1}｜主页点击正文】\n{text}")
            if len(samples) >= max_notes:
                break
        if not samples:
            raise RuntimeError("主页卡片可点击，但没有读取到可用帖子正文。")
        return samples

    def _extract_profile_post_text_samples(self, creator_url, max_notes=2):
        links = self._extract_profile_note_links(creator_url, max_notes)
        if not links:
            raise RuntimeError("主页没有提取到可用帖子链接。")
        self.log(f"主页帖子链接提取成功: {len(links)} 条；将尝试读取前 {max_notes} 篇正文。")

        notes = []
        files = []
        try:
            files, _ = self._run_mediacrawler_detail(
                links[:max_notes],
                timeout=240,
                fetch_comments=False,
                comment_limit=1,
            )
            for file_path in files:
                notes.extend(self._load_notes(file_path))
        except Exception as e:
            self.log(f"MediaCrawler 主页帖子详情抓取失败，尝试同 note_id 历史缓存: {e}")

        samples = []
        seen_ids = set()
        for link in links[:max_notes]:
            note_id = self._extract_xhs_note_id(link)
            note = None
            if notes:
                note = self._find_note_in_list_by_id(notes, note_id)
            if not note:
                cached = self._find_cached_note_by_url(link)
                if cached:
                    note, _ = cached
            if not note:
                try:
                    visible_samples = self._extract_note_page_visible_texts(
                        [link],
                        max_notes=1,
                        prefix="【账号帖子可见正文】",
                    )
                    if visible_samples:
                        samples.append(f"【账号主页帖子样本{len(samples) + 1}】\n{visible_samples[0]}")
                        if len(samples) >= max_notes:
                            break
                        continue
                except Exception as visible_error:
                    self.log(f"账号主页帖子可见文本兜底失败 {note_id}: {visible_error}")
                continue
            item_id = str(note.get("note_id") or note.get("id") or note_id)
            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            text = self._note_to_text(note, prefix_title="【账号帖子标题】", prefix_body="【账号帖子正文】")
            if text:
                samples.append(f"【账号主页帖子样本{len(samples) + 1}】\n{text}")
            if len(samples) >= max_notes:
                break

        if not samples:
            try:
                samples = self._extract_profile_clicked_detail_samples(creator_url, max_notes)
                if samples:
                    self.log(f"主页点击正文读取成功: {len(samples)} 篇。")
                    return samples
            except Exception as e:
                self.log(f"主页点击正文兜底也失败: {e}")
            raise RuntimeError("未读取到主页帖子正文。")
        return samples

    def _extract_note_page_visible_samples(self, note_links, max_notes):
        texts = self._extract_note_page_visible_texts(note_links, max_notes=max_notes, prefix="【账号帖子可见样本】")
        return [
            text.replace("【账号帖子可见样本】", f"【账号可见样本{idx + 1}｜帖子页面】", 1)
            for idx, text in enumerate(texts)
        ][:max_notes]

    def _extract_single_note_visible_text(self, note_url):
        samples = self._extract_note_page_visible_texts([note_url], max_notes=1, prefix="【源爆款可见正文】")
        if not samples:
            raise RuntimeError("帖子页面没有可用正文，可能是登录态失效、笔记不可浏览或需要 App 扫码。")
        return samples[0]

    def _extract_note_page_visible_texts(self, note_links, max_notes=1, prefix="【页面可见文本】"):
        links = [str(link or "").strip().strip("\"'") for link in note_links if str(link or "").strip()]
        links = [self._normalize_xhs_note_url(link) for link in links][:max_notes]
        if not links:
            return []

        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
links = {json.dumps(links, ensure_ascii=False)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()
async def main():
    results = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1440, "height": 980}},
        )
        page = await ctx.new_page()
        for url in links:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(9000)
                selectors = [
                    "#detail-title",
                    ".title",
                    ".note-content",
                    ".desc",
                    ".content",
                    "[class*=note-content]",
                    "[class*=desc]",
                ]
                parts = []
                for selector in selectors:
                    try:
                        texts = await page.locator(selector).all_inner_texts(timeout=2000)
                        parts.extend(texts)
                    except Exception:
                        pass
                body = await page.locator("body").inner_text(timeout=12000)
                title = await page.title()
                results.append({{"url": url, "title": title, "parts": parts, "body": body}})
            except Exception as exc:
                results.append({{"url": url, "title": "", "parts": [], "body": "", "error": str(exc)}})
        await ctx.close()
    print("__XHS_NOTE_VISIBLE_TEXTS__" + json.dumps(results, ensure_ascii=False))
asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            ["uv", "run", "python", "-c", script],
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=150,
        )
        marker = "__XHS_NOTE_VISIBLE_TEXTS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从帖子页面读取到可见文本。错误片段: {result.stderr[-260:]}")

        texts = []
        for item in json.loads(marker_line[len(marker):]):
            candidate = "\n".join([x for x in item.get("parts", []) if x.strip()])
            text = self._clean_visible_xhs_text(candidate, max_chars=1800)
            if not text:
                text = self._clean_visible_xhs_text(item.get("body", ""), max_chars=1800)
            if not text:
                continue
            texts.append(f"{prefix}\n{text}")
        return texts

    def _extract_profile_visible_samples(self, creator_url, max_notes):
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()
async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(8000)
        for _ in range(8):
            await page.mouse.wheel(0, 900)
            await page.wait_for_timeout(1000)
        cards = await page.locator('a[href*="/explore/"]').evaluate_all('''nodes => nodes.map(a => {{
            const parts = [a.innerText || ""];
            if (a.parentElement) parts.push(a.parentElement.innerText || "");
            if (a.parentElement && a.parentElement.parentElement) parts.push(a.parentElement.parentElement.innerText || "");
            const text = parts.sort((x, y) => y.length - x.length)[0] || "";
            const heatText = text.match(/[\\d.]+\\s*[万千]?/g)?.slice(-1)?.[0] || "";
            const parseHeat = (s) => {{
                if (!s) return 0;
                const n = parseFloat(s.replace(/[^\\d.]/g, "")) || 0;
                if (s.includes("万")) return Math.round(n * 10000);
                if (s.includes("千")) return Math.round(n * 1000);
                return Math.round(n);
            }};
            return {{ url: a.href || "", text, heat: parseHeat(heatText), heatText }};
        }}).sort((a, b) => (b.heat || 0) - (a.heat || 0))''')
        body = await page.locator("body").inner_text(timeout=12000)
        await ctx.close()
        print("__XHS_PROFILE_VISIBLE__" + json.dumps({{"cards": cards[:max_notes * 3], "body": body}}, ensure_ascii=False))
asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            ["uv", "run", "python", "-c", script],
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=120,
        )
        marker = "__XHS_PROFILE_VISIBLE__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从账号主页读取到可见文本。错误片段: {result.stderr[-260:]}")

        payload = json.loads(marker_line[len(marker):])
        samples = []
        seen = set()
        for card in payload.get("cards", []):
            text = self._clean_visible_xhs_text(card.get("text", ""))
            key = self._profile_visible_sample_key(text, card.get("url") or "")
            if not text or key in seen:
                continue
            seen.add(key)
            heat = f"｜可见热度{card.get('heatText')}" if card.get("heatText") else ""
            samples.append(f"【账号主页热门样本{len(samples) + 1}{heat}】\n{text}")
            if len(samples) >= max_notes:
                break

        if not samples:
            text = self._clean_visible_xhs_text(payload.get("body", ""))
            if text:
                samples.append(f"【账号主页可见样本1】\n{text}")
        return samples[:max_notes]

    def _profile_visible_sample_key(self, text, url=""):
        lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
        content_lines = []
        for line in lines:
            normalized = re.sub(r"^【[^】]+】", "", line).strip()
            if (
                not normalized
                or normalized in ("置顶", "赞过", "收藏", "评论")
                or re.fullmatch(r"[\d.]+[万千]?", normalized)
            ):
                continue
            content_lines.append(normalized)
        if content_lines:
            return content_lines[0][:80]
        return (url or "") + str(text or "")[:60]

    def _clean_visible_xhs_text(self, raw_text, max_chars=1400):
        text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"https?://\S+|www\.\S+", "", text)
        drop_contains = [
            "手机号登录",
            "登录后推荐更懂你的笔记",
            "微信扫码",
            "小红书如何扫码",
            "获取验证码",
            "用户协议",
            "隐私政策",
            "儿童/青少年个人信息保护规则",
            "新用户可直接登录",
            "帮助与反馈",
            "验证码",
            "扫码成功",
            "请在手机上确认",
            "重新扫码",
            "沪ICP备",
            "营业执照",
            "增值电信业务经营许可证",
            "医疗器械网络交易服务第三方平台备案",
            "互联网药品信息服务资格证书",
            "违法不良信息举报电话",
            "互联网举报中心",
            "网络文化经营许可证",
            "个性化推荐算法",
            "行吟信息科技",
            "关于我们",
            "当前笔记暂时无法浏览",
            "请打开小红书App扫码查看",
            "返回首页",
        ]
        lines = []
        for line in text.splitlines():
            line = re.sub(r"\s+", " ", line).strip()
            if not line:
                continue
            if any(token in line for token in drop_contains):
                continue
            if line in ("首页", "发现", "消息", "我", "登录", "关注", "粉丝", "获赞与收藏", "小红书", "RED", "直播", "发布", "通知", "更多", "活动"):
                continue
            lines.append(line)

        deduped = []
        seen = set()
        for line in lines:
            key = line[:120]
            if key in seen:
                continue
            seen.add(key)
            deduped.append(line)

        clean = self.clean_text("\n".join(deduped))
        if self._looks_like_login_wall(clean) or self._looks_like_unavailable_xhs_page(text) or len(clean) < 25:
            return ""
        return clean[:max_chars].strip()

    def _looks_like_login_wall(self, text):
        markers = ["手机号登录", "登录后推荐", "获取验证码", "用户协议", "隐私政策", "扫码", "扫码成功", "请在手机上确认", "重新扫码"]
        hit_count = sum(1 for marker in markers if marker in (text or ""))
        return hit_count >= 3 and len(text or "") < 500

    def _looks_like_unavailable_xhs_page(self, text):
        markers = ["当前笔记暂时无法浏览", "请打开小红书App扫码查看", "沪ICP备", "营业执照", "返回首页"]
        hit_count = sum(1 for marker in markers if marker in (text or ""))
        return hit_count >= 2

    def update_latest_trends(self):
        self.log("正在触发 TrendRadar 更新热点库。")
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["MPLBACKEND"] = "Agg"
            result = subprocess.run(
                ["uv", "run", "python", "-m", "trendradar"],
                cwd=TRENDRADAR_DIR,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                env=env,
                timeout=240,
            )
            if result.returncode == 0:
                self.log("TrendRadar 更新完成。")
            else:
                self.log(f"TrendRadar 更新可能失败，将读取已有数据库: {result.stderr[-260:]}")
        except Exception as e:
            self.log(f"无法启动 TrendRadar，将读取已有数据库: {e}")

    def fetch_trends(self, manual_trends="", run_trendradar=False):
        manual_trends = self.clean_text(manual_trends)
        if run_trendradar:
            self.update_latest_trends()
        try:
            candidates = []
            candidates.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "news" / "*.db")))
            candidates.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "sqlite" / "*.db")))
            db_files = sorted(set(candidates), key=os.path.getmtime)
            if not db_files:
                return manual_trends or "今日暂无可用热点数据库。"
            latest_db = db_files[-1]
            conn = sqlite3.connect(latest_db)
            cursor = conn.cursor()
            table_names = [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            trends = []
            if "news_items" in table_names:
                cursor.execute("SELECT title FROM news_items LIMIT 10")
                trends = [row[0] for row in cursor.fetchall()]
            elif "news" in table_names:
                cursor.execute("SELECT title FROM news LIMIT 10")
                trends = [row[0] for row in cursor.fetchall()]
            conn.close()
            self.log(f"TrendRadar 热点读取成功: {Path(latest_db).name}")
            return "\n".join([f"- {title}" for title in trends]) if trends else manual_trends
        except Exception as e:
            self.log(f"TrendRadar 读取失败: {e}")
            return manual_trends or f"暂未读取到热点数据: {e}"

    def fetch_relevant_trends(self, target_domain="", viral_text="", user_history="", manual_trends="", run_trendradar=False):
        manual_trends = self.clean_text(manual_trends)
        if run_trendradar:
            self.update_latest_trends()

        candidates = []
        latest_db = ""
        try:
            candidates, latest_db = self._read_trend_candidates(limit=160)
        except Exception as e:
            self.log(f"TrendRadar 候选热点读取失败: {e}")

        web_candidates = []
        for query in self._build_web_trend_queries(target_domain, viral_text, user_history):
            try:
                items = self._search_web_trends(query, limit=5)
                web_candidates.extend(items)
                if items:
                    self.log(f"网页搜索热点读取成功: “{query}” 返回 {len(items)} 条。")
            except Exception as e:
                self.log(f"网页搜索热点读取失败: “{query}” - {e}")

        api_candidates = []
        if len(web_candidates) < 3:
            try:
                api_candidates = self._fetch_external_hot_api_candidates(limit_per_source=8)
                if api_candidates:
                    self.log(f"外部热榜 API 自动兜底读取成功: {len(api_candidates)} 条。")
            except Exception as e:
                self.log(f"外部热榜 API 自动兜底失败: {e}")
        else:
            self.log(f"网页搜索已返回 {len(web_candidates)} 条候选，跳过外部热榜 API，避免演示等待过久。")

        domain_fallback_candidates = []
        if len(web_candidates) < 3:
            domain_fallback_candidates = self._build_domain_fallback_trends(target_domain)
            if domain_fallback_candidates:
                self.log(f"网页搜索可用结果不足，启用目标赛道备用话题: {len(domain_fallback_candidates)} 条。")

        if web_candidates:
            seen_web = set()
            deduped = []
            for item in web_candidates:
                key = (item.get("title", ""), item.get("url", ""))
                if key in seen_web:
                    continue
                seen_web.add(key)
                deduped.append(item)
            web_candidates = deduped[:12]
            candidates.extend(web_candidates)

        if api_candidates:
            seen_api = set()
            deduped_api = []
            for item in api_candidates:
                key = (item.get("title", ""), item.get("platformName", ""))
                if key in seen_api:
                    continue
                seen_api.add(key)
                deduped_api.append(item)
            api_candidates = deduped_api[:40]
            candidates.extend(api_candidates)

        if domain_fallback_candidates:
            candidates.extend(domain_fallback_candidates)

        if manual_trends:
            for idx, line in enumerate([x.strip("- 　\t") for x in manual_trends.splitlines() if x.strip()]):
                candidates.append({
                    "title": line,
                    "platformId": "manual",
                    "platformName": "手动补充",
                    "rank": idx + 1,
                    "url": "",
                })

        ranked = self._rank_trends(candidates, target_domain, viral_text, user_history)
        strong_or_medium = [item for item in ranked if item["score"] >= 1.4]
        relevant = strong_or_medium[:8]
        recommended = strong_or_medium[:5]

        trend_text = self._format_trends_for_prompt(recommended)
        self.source_info["trends"] = {
            "mode": "trendradar_plus_web_relevance_rank",
            "dbFile": latest_db,
            "candidateCount": len(candidates),
            "webCandidateCount": len(web_candidates),
            "apiCandidateCount": len(api_candidates),
            "domainFallbackCount": len(domain_fallback_candidates),
            "displayCount": len(relevant),
            "recommendedCount": len(recommended),
        }
        self.log(
            f"相关热点筛选完成: 按目标赛道“{target_domain or '未指定'}”筛选；"
            f"TrendRadar/手动/网页/API/备用话题候选共 {len(candidates)} 条，网页 {len(web_candidates)} 条，API {len(api_candidates)} 条，备用 {len(domain_fallback_candidates)} 条，展示 {len(relevant)} 条，"
            f"高/中相关 {len([x for x in relevant if x['score'] >= 1.4])} 条。源帖子只用于结构拆解，不作为热点搜索主方向。"
        )
        return {
            "trend_text": trend_text,
            "items": relevant,
            "recommended_items": recommended,
            "db_file": latest_db,
            "candidate_count": len(candidates),
            "web_candidate_count": len(web_candidates),
            "api_candidate_count": len(api_candidates),
            "domain_fallback_count": len(domain_fallback_candidates),
        }

    def _build_web_trend_queries(self, target_domain="", viral_text="", user_history=""):
        # 热点搜索以目标赛道为主。源帖子只负责提供“爆款结构”，不能把搜索方向带偏。
        target_text = f"{target_domain}".lower()
        fallback_text = f"{target_domain}\n{viral_text[:120]}\n{user_history[:120]}".lower()
        domain = self.clean_text(target_domain) or "内容创作"
        query_map = {
            "美食": ["美食 热点 趋势", "美食 食谱 探店 热点", "减脂 低卡 食谱 热点"],
            "旅游": ["旅游 热点 趋势", "旅游 攻略 城市 热点", "周末 出行 本地生活 热点"],
            "本地生活": ["本地生活 热点", "城市 探店 周末 热点"],
            "半导体": ["半导体 芯片 热点 趋势", "微电子 校招 芯片 热点"],
            "微电子": ["微电子 半导体 热点 趋势", "芯片 校招 实习 热点"],
            "职场": ["职场 热点 趋势", "求职 校招 面试 热点"],
            "美妆": ["美妆 护肤 热点 趋势", "化妆 护肤 种草 热点"],
            "AI": ["AI 大模型 热点 趋势", "人工智能 应用 热点"],
            "财经": ["财经 投资 热点 趋势", "A股 基金 消费 热点"],
        }
        queries = []
        for key, values in query_map.items():
            if key.lower() in target_text:
                queries.extend(values)
        if not queries:
            for key, values in query_map.items():
                if key.lower() in fallback_text:
                    queries.extend(values[:1])
        if not queries:
            queries.append(f"{domain} 热点 趋势")
            queries.append(f"{domain} 最新 话题")
        return list(dict.fromkeys(queries))[:3]

    def _search_web_trends(self, query, limit=5):
        query = (query or "").strip()
        if not query:
            return []

        attempts = [
            (
                "搜狗新闻搜索",
                "sogou_news",
                "https://news.sogou.com/news?" + urllib.parse.urlencode({
                    "query": query,
                }),
            ),
            (
                "搜狗网页搜索",
                "sogou_news",
                "https://www.sogou.com/web?" + urllib.parse.urlencode({
                    "query": query,
                }),
            ),
            (
                "Bing 网页搜索",
                "bing_html",
                "https://www.bing.com/search?" + urllib.parse.urlencode({
                    "q": query,
                    "mkt": "zh-CN",
                    "setlang": "zh-CN",
                }),
            ),
            (
                "Bing News RSS",
                "rss",
                "https://www.bing.com/news/search?" + urllib.parse.urlencode({
                    "q": query,
                    "format": "rss",
                    "mkt": "zh-CN",
                    "setlang": "zh-CN",
                }),
            ),
        ]

        errors = []
        for source_name, parser_name, endpoint in attempts:
            try:
                page_text = self._fetch_url_text(endpoint, timeout=6)
                if parser_name == "rss":
                    items = self._parse_news_rss(page_text, source_name, query, limit)
                elif parser_name == "bing_html":
                    items = self._parse_bing_html_results(page_text, source_name, query, limit)
                else:
                    items = self._parse_sogou_results(page_text, source_name, query, limit)
                if items:
                    return items
                errors.append(f"{source_name}: 无可用结果")
            except Exception as e:
                errors.append(f"{source_name}: {e}")
        raise RuntimeError("；".join(errors[:4]) or "网页搜索无返回")

    def _fetch_url_text(self, url, timeout=10):
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Cache-Control": "no-cache",
        })
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(700000)
        return raw.decode("utf-8", errors="ignore").lstrip()

    def _parse_news_rss(self, xml_text, source_name, query, limit):
        if not (xml_text.startswith("<?xml") or "<rss" in xml_text[:800].lower()):
            raise ValueError("搜索服务返回的不是 RSS/XML")
        root = ET.fromstring(xml_text)
        items = []
        for idx, node in enumerate(root.findall(".//item")[:limit]):
            title = html.unescape((node.findtext("title") or "").strip())
            link = (node.findtext("link") or "").strip()
            desc = self._strip_html(node.findtext("description") or "")
            item = self._web_result_item(title, link, desc, source_name, query, idx + 1)
            if item:
                items.append(item)
        return items

    def _parse_bing_html_results(self, page_text, source_name, query, limit):
        items = []
        seen = set()
        for match in re.finditer(r"<h2[^>]*>(.*?)</h2>", page_text, re.S | re.I):
            block = match.group(1)
            link_match = re.search(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>", block, re.S | re.I)
            title = self._strip_html(block)
            url = html.unescape(link_match.group(1)) if link_match else ""
            if not self._looks_like_search_result(title, url, query):
                continue
            freshness_words = ["热点", "趋势", "热度", "增长", "升温", "暑期", "端午", "假期", "文旅", "消费", "市场", "2026"]
            if not any(word.lower() in title.lower() for word in freshness_words):
                continue
            key = (title, url)
            if key in seen:
                continue
            seen.add(key)
            items.append(self._web_result_item(title, url, "", source_name, query, len(items) + 1))
            if len(items) >= limit:
                break
        return [item for item in items if item]

    def _parse_sogou_results(self, page_text, source_name, query, limit):
        items = []
        seen = set()
        patterns = [
            r"<h3[^>]*class=[\"'][^\"']*vr-title[^\"']*[\"'][^>]*>(.*?)</h3>",
            r"<h2[^>]*>(.*?)</h2>",
            r"<h3[^>]*>(.*?)</h3>",
        ]
        for pattern in patterns:
            for match in re.finditer(pattern, page_text, re.S | re.I):
                block = match.group(1)
                link_match = re.search(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>", block, re.S | re.I)
                title = self._strip_html(block)
                url = html.unescape(link_match.group(1)) if link_match else ""
                if url.startswith("/"):
                    url = "https://www.sogou.com" + url
                if not self._looks_like_search_result(title, url, query):
                    continue
                key = (title, url)
                if key in seen:
                    continue
                seen.add(key)
                items.append(self._web_result_item(title, url, "", source_name, query, len(items) + 1))
                if len(items) >= limit:
                    return [item for item in items if item]
        return [item for item in items if item]

    def _looks_like_search_result(self, title, url, query):
        title = self.clean_text(title)
        if len(title) < 6 or len(title) > 120:
            return False
        bad_words = ["Microsoft 必应", "百度安全验证", "登录", "隐私", "用户协议", "帮助与反馈"]
        if any(word in title for word in bad_words):
            return False
        bad_patterns = [
            "百度百科", "汉语词语", "是什么意思", "是指", "怎么读", "拼音",
            "携程旅行网", "携程 旅游 攻略", "马蜂窝", "穷游网", "同程旅行", "去哪儿旅游",
        ]
        if any(word in title for word in bad_patterns):
            return False
        query_terms = [x for x in re.split(r"[\s,，/、|｜]+", query) if len(x) >= 2]
        matched_terms = [term for term in query_terms if term.lower() in title.lower()]
        if query_terms and not matched_terms:
            return False
        trend_words = ["热点", "趋势", "热度", "增长", "升温", "暑期", "端午", "假期", "文旅", "出游", "旅行", "旅游", "攻略", "城市", "本地", "消费", "市场"]
        if query_terms and len(matched_terms) < 2 and not any(word.lower() in title.lower() for word in trend_words):
            return False
        return bool(url) or any(term.lower() in title.lower() for term in query_terms)

    def _web_result_item(self, title, url, snippet, source_name, query, rank):
        title = self.clean_text(self._strip_html(title))
        snippet = self.clean_text(self._strip_html(snippet))[:240]
        if not title:
            return None
        return {
            "title": title,
            "platformId": "web_search",
            "platformName": f"网页搜索/{source_name}",
            "rank": rank,
            "url": url,
            "snippet": snippet,
            "query": query,
        }

    def _build_domain_fallback_trends(self, target_domain):
        domain_text = (target_domain or "").lower()
        fallback_map = {
            "旅游": [
                ("暑期出游热度上涨，短途周末游和避暑游更容易被收藏", "可作为选题场景：把原爆款的结果感迁移成“路线省心/预算清楚/避坑明确”。"),
                ("城市 Citywalk、夜游、县城文旅仍适合做低门槛攻略", "可作为开头钩子：不用请长假，也能完成一次高体验出行。"),
                ("亲子游、毕业旅行、情侣周末游的决策焦虑高", "可转成清单型内容：适合谁、花多少钱、怎么安排。"),
                ("本地生活探店与旅行攻略正在融合", "可把餐饮/路线/拍照点串成一条可执行路线。"),
            ],
            "本地生活": [
                ("周末吃喝玩乐清单天然适合收藏转发", "可用“少踩坑、省时间、直接照做”的表达。"),
                ("城市新店、展览、夜市、商圈活动适合做即时攻略", "可把热点作为开头场景，再落到用户可执行路线。"),
                ("低预算高体验的本地玩法更容易打动学生和年轻上班族", "可强化价格、交通、排队时间和替代方案。"),
            ],
            "半导体": [
                ("AI 算力和先进封装持续影响芯片岗位讨论", "可结合求职/项目经历，写成校招生能听懂的建议。"),
                ("校招、暑期实习、项目经历仍是学生最焦虑的问题", "适合用清单感拆成可执行准备路线。"),
            ],
            "微电子": [
                ("芯片岗位竞争加剧，项目经历和方向选择是高频焦虑", "适合转成过来人视角的避坑建议。"),
                ("AI 与传统 IC 方向如何取舍，容易引发评论区讨论", "可做成二选一误区拆解。"),
            ],
            "职场": [
                ("暑期实习、校招提前批和简历优化是求职高频话题", "适合做成一步一步照做的清单。"),
                ("年轻人对低效加班、画大饼、无效成长更敏感", "适合用扎心开头承接情绪。"),
            ],
            "美食": [
                ("低卡、高蛋白、空气炸锅、懒人快手菜适合收藏型内容", "可保留结果感和步骤感。"),
                ("夏季轻食、夜宵、家常菜改造适合做场景化选题", "可用具体场景触发代入。"),
            ],
        }
        selected = []
        for key, values in fallback_map.items():
            if key.lower() in domain_text:
                selected.extend(values)
        if not selected:
            selected = [
                (f"{target_domain or '目标赛道'}近期热点不足，优先围绕读者高频痛点做选题", "不要硬蹭热点，用源爆款结构放大痛点和结果感。"),
                (f"{target_domain or '目标赛道'}适合做清单、避坑、低门槛行动方案", "把抽象建议改成可执行步骤。"),
            ]
        candidates = []
        for idx, (title, snippet) in enumerate(selected[:8]):
            candidates.append({
                "title": title,
                "platformId": "domain_fallback",
                "platformName": "目标赛道备用话题",
                "rank": idx + 1,
                "url": "",
                "snippet": snippet,
                "query": self.clean_text(target_domain),
            })
        return candidates

    def _fetch_external_hot_api_candidates(self, limit_per_source=10):
        endpoints = [
            ("百度热搜", "https://api.vvhan.com/api/hotlist?type=baidu"),
            ("微博热搜", "https://api.vvhan.com/api/hotlist?type=weibo"),
            ("抖音热榜", "https://api.vvhan.com/api/hotlist?type=douyin"),
        ]
        candidates = []
        errors = []
        for source_name, url in endpoints:
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
                    "Accept": "application/json,text/plain,*/*",
                })
                with urllib.request.urlopen(req, timeout=2) as response:
                    raw = response.read().decode("utf-8", errors="ignore")
                data = json.loads(raw)
                items = self._extract_hot_api_items(data)
                for idx, item in enumerate(items[:limit_per_source]):
                    title = self.clean_text(item.get("title") or item.get("name") or item.get("word") or "")
                    if not title:
                        continue
                    candidates.append({
                        "title": title,
                        "platformId": "external_hot_api",
                        "platformName": source_name,
                        "rank": int(item.get("rank") or item.get("index") or idx + 1),
                        "url": item.get("url") or item.get("link") or item.get("mobileUrl") or "",
                        "snippet": self.clean_text(item.get("desc") or item.get("hot") or item.get("metrics") or "")[:160],
                    })
            except Exception as e:
                errors.append(f"{source_name}: {e}")
        if not candidates and errors:
            raise RuntimeError("；".join(errors[:3]))
        return candidates

    def _extract_hot_api_items(self, data):
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if not isinstance(data, dict):
            return []
        for key in ("data", "list", "result", "news", "items"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                nested = self._extract_hot_api_items(value)
                if nested:
                    return nested
        return []

    def _strip_html(self, text):
        clean = re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))
        return re.sub(r"\s+", " ", clean).strip()

    def _read_trend_candidates(self, limit=160):
        candidates = []
        paths = []
        paths.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "news" / "*.db")))
        paths.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "sqlite" / "*.db")))
        db_files = sorted(set(paths), key=os.path.getmtime)
        if not db_files:
            return [], ""

        latest_db = db_files[-1]
        conn = sqlite3.connect(latest_db)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        table_names = [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        if "news_items" in table_names:
            rows = cursor.execute(
                """
                SELECT n.title, n.platform_id, n.rank, n.url, n.mobile_url,
                       COALESCE(p.name, n.platform_id) AS platform_name
                FROM news_items n
                LEFT JOIN platforms p ON p.id = n.platform_id
                ORDER BY n.rank ASC, n.id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            for row in rows:
                candidates.append({
                    "title": row["title"] or "",
                    "platformId": row["platform_id"] or "",
                    "platformName": row["platform_name"] or row["platform_id"] or "",
                    "rank": int(row["rank"] or 999),
                    "url": row["url"] or row["mobile_url"] or "",
                })
        elif "news" in table_names:
            rows = cursor.execute("SELECT title FROM news LIMIT ?", (limit,)).fetchall()
            for idx, row in enumerate(rows):
                candidates.append({
                    "title": row["title"] if isinstance(row, sqlite3.Row) else row[0],
                    "platformId": "news",
                    "platformName": "热点库",
                    "rank": idx + 1,
                    "url": "",
                })
        conn.close()
        self.log(f"TrendRadar 热点候选读取成功: {Path(latest_db).name}，候选 {len(candidates)} 条。")
        return candidates, str(latest_db)

    def _rank_trends(self, candidates, target_domain="", viral_text="", user_history=""):
        keywords = self._build_relevance_keywords(target_domain, viral_text, user_history)
        ranked = []
        for item in candidates:
            title = item.get("title", "")
            search_text = " ".join([
                title,
                item.get("snippet", ""),
                item.get("platformName", ""),
            ])
            matched = []
            score = 0.0
            lower_title = search_text.lower()
            for keyword, weight in keywords.items():
                if keyword and keyword.lower() in lower_title:
                    matched.append(keyword)
                    score += weight

            rank = int(item.get("rank") or 999)
            if item.get("platformId") == "web_search":
                if matched:
                    score += 0.8
                if rank <= 5:
                    score += 0.3
            else:
                if rank <= 10:
                    score += 0.35
                elif rank <= 30:
                    score += 0.18

            if any(word in lower_title for word in ["攻略", "避坑", "清单", "路线", "预算", "新手", "第一次", "周末"]):
                score += 0.25

            fit_level = "高相关" if score >= 2.4 else "中相关" if score >= 1.4 else "弱相关"
            ranked.append({
                "title": title,
                "platformId": item.get("platformId", ""),
                "platformName": item.get("platformName", "") or item.get("platformId", ""),
                "rank": rank,
                "url": item.get("url", ""),
                "snippet": item.get("snippet", ""),
                "query": item.get("query", ""),
                "score": round(score, 2),
                "fitLevel": fit_level,
                "matchedKeywords": matched[:8],
                "reason": self._trend_reason(fit_level, matched),
                "usageSuggestion": self._trend_usage_suggestion(title, target_domain, fit_level, matched),
            })

        ranked.sort(key=lambda x: (x["score"], -max(1, 120 - x["rank"])), reverse=True)
        return ranked

    def _build_relevance_keywords(self, target_domain="", viral_text="", user_history=""):
        keywords = {}

        def add(word, weight):
            word = self.clean_text(word).strip().lower()
            if len(word) < 2 or len(word) > 16:
                return
            keywords[word] = max(keywords.get(word, 0), weight)

        target_text = target_domain or ""
        context_text = f"{viral_text[:260]}\n{user_history[:260]}"
        base_text = f"{target_text}\n{context_text}"
        for part in re.split(r"[/,，、\s|｜]+", target_domain or ""):
            add(part, 2.2)

        domain_map = {
            "旅游": ["旅游", "旅行", "攻略", "景区", "酒店", "民宿", "机票", "高铁", "城市", "路线", "周末", "亲子", "避坑", "打卡", "出行", "门票", "美食", "本地", "生活", "露营", "自驾", "citywalk", "文旅", "暑期", "假期", "端午", "消费", "热度"],
            "本地生活": ["本地", "城市", "周末", "吃喝玩乐", "探店", "路线", "攻略", "避坑", "美食", "商圈", "展览", "打卡"],
            "半导体": ["半导体", "芯片", "微电子", "IC", "校招", "秋招", "实习", "项目", "薪资", "大模型", "AI", "PCB", "英伟达", "台积电", "华为"],
            "职场": ["职场", "求职", "校招", "秋招", "实习", "简历", "面试", "薪资", "跳槽", "转行", "offer", "HR"],
            "美妆": ["美妆", "护肤", "化妆", "口红", "粉底", "防晒", "变美", "种草", "测评"],
            "美食": ["美食", "食谱", "菜谱", "减脂餐", "低卡", "鸡胸肉", "空气炸锅", "食材", "家常菜", "探店", "餐饮"],
            "AI": ["AI", "大模型", "DeepSeek", "OpenAI", "算力", "智能体", "应用", "提示词", "模型"],
            "财经": ["A股", "基金", "股票", "投资", "黄金", "利率", "IPO", "消费", "避雷", "行情"],
        }
        for domain_key, words in domain_map.items():
            if domain_key.lower() in base_text.lower():
                for word in words:
                    add(word, 1.25)

        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}", target_text):
            if token in ("这个", "真的", "一个", "可以", "没有", "什么", "如何", "就是", "自己"):
                continue
            add(token, 0.45)
        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}", context_text):
            if token in ("这个", "真的", "一个", "可以", "没有", "什么", "如何", "就是", "自己"):
                continue
            add(token, 0.12)
        return keywords

    def _trend_reason(self, fit_level, matched):
        if matched:
            return f"{fit_level}：命中 {', '.join(matched[:5])}"
        return f"{fit_level}：未命中强关键词，仅作为泛热点参考"

    def _trend_usage_suggestion(self, title, target_domain, fit_level, matched):
        if fit_level == "高相关":
            return "可作为正文场景或开头钩子，但需要回到目标账号的人设表达。"
        if fit_level == "中相关":
            return "可作为辅助背景，不建议强行把全文写成新闻解读。"
        return "不建议硬蹭；除非能自然连接到读者痛点，否则只做灵感参考。"

    def _format_trends_for_prompt(self, trend_items):
        if not trend_items:
            return "没有筛到明显相关热点，不要硬蹭热点。"
        lines = []
        for item in trend_items:
            snippet = f"｜摘要: {item.get('snippet', '')[:90]}" if item.get("snippet") else ""
            query = f"｜搜索词: {item.get('query', '')}" if item.get("query") else ""
            lines.append(
                f"- [{item['fitLevel']} score={item['score']} {item['platformName']}#{item['rank']}] "
                f"{item['title']}｜命中: {', '.join(item['matchedKeywords']) or '无'}{query}{snippet}｜建议: {item['usageSuggestion']}"
            )
        return "\n".join(lines)

    def _new_content_files(self, json_dir, before_files, start_ts, pattern="*_contents_*.json"):
        all_files = sorted(glob.glob(os.path.join(json_dir, pattern)), key=os.path.getmtime)
        return [f for f in all_files if f not in before_files or os.path.getmtime(f) >= start_ts - 1]

    def _load_notes(self, file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else [data]

    def _note_to_text(self, note, prefix_title="", prefix_body=""):
        title = note.get("title", "") or note.get("note_title", "") or note.get("作品标题", "")
        desc = note.get("desc", "") or note.get("content", "") or note.get("作品描述", "")
        return self.clean_text(f"{prefix_title}{title}\n{prefix_body}{desc}")

    def _load_comment_samples(self, comment_files, limit=10, note_id=""):
        samples = []
        seen = set()
        note_id = str(note_id or "")
        for file_path in comment_files:
            for item in self._load_notes(file_path):
                item_note_id = str(item.get("note_id") or item.get("noteId") or item.get("id") or "")
                if note_id and item_note_id != note_id:
                    continue
                content = self.clean_text(item.get("content") or item.get("comment_content") or "")
                if not content or content in seen:
                    continue
                seen.add(content)
                samples.append(content)
                if len(samples) >= limit:
                    return samples
        return samples

    def normalize_inputs(self, viral_text, target_domain, user_history="", desired_tone="", trends="", viral_comments=""):
        return {
            "viral_text_clean": self.clean_text(viral_text),
            "viral_comments_clean": self.clean_text(viral_comments),
            "target_domain": self.clean_text(target_domain),
            "user_history_clean": self.clean_text(user_history),
            "desired_tone": self.clean_text(desired_tone),
            "trends": self.clean_text(trends),
        }

    def extract_user_persona(self, target_domain, user_history="", desired_tone=""):
        if not user_history:
            return self._fallback_persona(target_domain, desired_tone)
        prompt = f"""
你是“账号风格指纹分析师”。请基于下面少量账号样本，提炼这个账号可复用的风格指纹。
不要复述样本内容，不评价账号好坏，只提炼结构、语气和写作习惯。

【目标赛道】
{target_domain}

【用户希望的语气】
{desired_tone or "未指定，请从样本中判断"}

【账号样本】
{user_history}

请输出严格 JSON，字段必须包含：
{{
  "domain": "赛道定位",
  "positioning": "一句话人设",
  "audience_pain_points": ["受众痛点1", "受众痛点2", "受众痛点3"],
  "tone": "说话语气，要具体",
  "structure_fingerprint": {{
    "title_patterns": ["常用标题结构1", "常用标题结构2"],
    "opening_hooks": ["开头如何抓人", "开头如何抓人"],
    "paragraph_rhythm": "段落长短、换行、感叹号、反问、数字清单的使用习惯",
    "body_logic": ["正文推进步骤1", "正文推进步骤2", "正文推进步骤3"],
    "evidence_style": "通常用什么证明观点",
    "emotion_curve": "读者情绪如何被推动",
    "cta_style": "结尾通常如何引导收藏、评论、私信或行动"
  }},
  "writing_rules": ["后续仿写必须遵守的规则1", "规则2", "规则3"],
  "content_boundaries": ["不应该写什么", "表达上要避开什么"]
}}
"""
        return self._call_llm_json(prompt)

    def extract_viral_skeleton(self, viral_text):
        prompt = f"""
你是“爆款解剖师”。请对下面这篇爆款文案做“剥肉留骨”：
不要复述它讲了什么具体行业内容，而要提炼它为什么容易传播。

【爆款原文】
{viral_text}

【可选：少量读者评论反馈】
{self.viral_comments_text or "未抓取评论。本次只依据正文拆解。"}

请输出 JSON，字段必须包含：
{{
  "one_sentence_summary": "这篇原文表面上在讲什么",
  "hook": "开头钩子：如何在前 3 秒抓住读者",
  "core_conflict": "核心冲突/焦虑/欲望是什么",
  "emotional_arc": ["情绪步骤1", "情绪步骤2", "情绪步骤3", "情绪步骤4"],
  "body_structure": ["正文结构步骤1", "正文结构步骤2", "正文结构步骤3"],
  "viral_devices": ["使用了哪些爆款技巧"],
  "reusable_formula": "把这篇文章抽象成一个可填空的爆款公式",
  "call_to_action": "结尾如何引导收藏/评论/行动",
  "imitation_constraints": ["迁移到其他赛道时必须保留什么", "哪些具体内容不能照搬"]
}}
"""
        return self._call_llm_json(prompt)

    def brainstorm_topics(self, persona, skeleton, trends=""):
        prompt = f"""
你是“跨领域选题策划总监”。现在要把一个爆款文案的传播骨架，迁移到目标账号的赛道里。

【目标账号人设】
{json.dumps(persona, ensure_ascii=False, indent=2)}

【可复用爆款骨架】
{json.dumps(skeleton, ensure_ascii=False, indent=2)}

【TrendRadar 今日热点弹药】
{trends or "没有可用热点。若无合适热点，不要硬蹭，优先保证选题自然。"}

先不要写全文，只策划 3 个方向。每个方向必须做到：
1. 保留原爆款的底层结构和情绪节奏。
2. 换成目标赛道里的真实问题、真实场景、真实痛点。
3. 只能使用上方标记为“高相关”或“中相关”的热点；弱相关热点不要使用，明确写“未使用，不硬蹭”。
4. 看起来像原创选题，而不是洗稿。

输出 JSON，字段必须包含：
{{
  "topic_options": [
    {{
      "title_idea": "拟定标题",
      "target_reader": "这条打中谁",
      "migration_logic": "如何把原骨架迁移过来",
      "used_trend": "使用了哪条热点；如果没用，写'未使用，不硬蹭'",
      "content_angle": "正文应该怎么展开",
      "risk_note": "写作时要避开什么雷"
    }}
  ]
}}
"""
        data = self._call_llm_json(prompt)
        data["topic_options"] = data.get("topic_options", [])[:3]
        return data

    def extract_account_profile(self, payload):
        creator_history = self.fetch_creator_style_samples(
            creator_url=payload.get("creatorUrl") or "",
            max_notes=3,
            manual_history=payload.get("manualHistory") or "",
        )
        target_domain = payload.get("targetDomain") or "旅游攻略/本地生活"
        desired_tone = payload.get("desiredTone") or ""
        persona = self.extract_user_persona(target_domain, creator_history, desired_tone)
        inputs = {
            "target_domain": self.clean_text(target_domain),
            "user_history_clean": self.clean_text(creator_history),
            "desired_tone": self.clean_text(desired_tone),
        }
        return {
            "status": "success",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "persona": persona,
            "profileForWorkflow": self._profile_for_workflow(persona),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }

    def extract_post_and_trends(self, payload):
        viral_text = self.fetch_viral_source(
            post_url=payload.get("viralUrl") or "",
            manual_viral_text=payload.get("manualViralText") or "",
            fetch_comments=bool(payload.get("fetchComments")),
            comment_limit=int(payload.get("commentLimit") or 10),
        )
        user_history = payload.get("manualHistory") or ""
        target_domain = payload.get("targetDomain") or "旅游攻略/本地生活"
        desired_tone = payload.get("desiredTone") or ""
        trend_bundle = self.fetch_relevant_trends(
            target_domain=target_domain,
            viral_text=viral_text,
            user_history=user_history,
            manual_trends=payload.get("manualTrends") or "",
            run_trendradar=bool(payload.get("runTrendradar")),
        )
        inputs = self.normalize_inputs(
            viral_text,
            target_domain,
            user_history,
            desired_tone,
            trend_bundle.get("trend_text") or "",
            self.viral_comments_text,
        )
        skeleton = self.extract_viral_skeleton(inputs["viral_text_clean"])
        persona = payload.get("persona") or {}
        if persona:
            topics_data = self.brainstorm_topics(persona, skeleton, inputs["trends"])
            topic_options = topics_data.get("topic_options", [])
            topic_options = self._attach_recommended_trends_to_topics(
                topic_options,
                trend_bundle.get("recommended_items") or [],
            )
        else:
            topic_options = []
        return {
            "status": "success",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "viralSkeleton": skeleton,
            "topicOptions": topic_options,
            "trendInsights": trend_bundle,
            "skeletonForWorkflow": self._skeleton_for_workflow(skeleton),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }

    def _attach_recommended_trends_to_topics(self, topic_options, recommended_items):
        if not topic_options or not recommended_items:
            return topic_options
        updated = []
        for idx, topic in enumerate(topic_options[:3]):
            item = recommended_items[idx % len(recommended_items)]
            used_trend = str(topic.get("used_trend") or "").strip()
            if not used_trend or "未使用" in used_trend or "不硬蹭" in used_trend:
                topic["used_trend"] = f"{item.get('title', '')}（{item.get('fitLevel', '相关')}，来源：{item.get('platformName', '')}）"
            usage = item.get("usageSuggestion") or "作为现实背景或开头钩子使用。"
            query = f"；搜索词：{item.get('query')}" if item.get("query") else ""
            snippet = f"；摘要：{item.get('snippet')[:80]}" if item.get("snippet") else ""
            content_angle = str(topic.get("content_angle") or "").strip()
            trend_note = f"热点融入：把“{item.get('title', '')}”作为开头钩子/现实案例，{usage}{query}{snippet}"
            if trend_note not in content_angle:
                topic["content_angle"] = f"{content_angle}\n{trend_note}".strip()
            updated.append(topic)
        return updated

    def _profile_for_workflow(self, persona):
        fp = persona.get("structure_fingerprint") or {}
        structure = fp.get("body_logic") or fp.get("title_patterns") or []
        if not isinstance(structure, list):
            structure = [str(structure)]
        pain_points = persona.get("audience_pain_points") or []
        if not isinstance(pain_points, list):
            pain_points = [str(pain_points)]
        rules = persona.get("writing_rules") or []
        boundaries = persona.get("content_boundaries") or []
        return {
            "positioning": persona.get("positioning") or persona.get("domain") or "",
            "persona": persona.get("positioning") or persona.get("tone") or "",
            "audience": "；".join(pain_points),
            "content": persona.get("domain") or "",
            "language": persona.get("tone") or "",
            "visual": fp.get("paragraph_rhythm") or "",
            "emotion": fp.get("emotion_curve") or "",
            "structure": structure,
            "interaction": fp.get("cta_style") or "",
            "conversion": "；".join(boundaries[:2]) if boundaries else "暂无明确转化路径",
            "writingRules": rules,
            "rawSkillA": persona,
        }

    def _skeleton_for_workflow(self, skeleton):
        structure = skeleton.get("body_structure") or []
        if not isinstance(structure, list):
            structure = [str(structure)]
        arc = skeleton.get("emotional_arc") or []
        devices = skeleton.get("viral_devices") or []
        if not isinstance(arc, list):
            arc = [str(arc)]
        if not isinstance(devices, list):
            devices = [str(devices)]
        emotion_parts = [skeleton.get("core_conflict") or ""] + arc
        return {
            "hook": skeleton.get("hook") or "",
            "emotion": " -> ".join([str(x) for x in emotion_parts if x]),
            "structure": structure,
            "driver": "；".join([str(x) for x in devices if x]) or skeleton.get("call_to_action") or "",
            "rawSkillA": skeleton,
        }

    def run(self, payload):
        viral_text = self.fetch_viral_source(
            post_url=payload.get("viralUrl") or "",
            manual_viral_text=payload.get("manualViralText") or "",
            fetch_comments=bool(payload.get("fetchComments")),
            comment_limit=int(payload.get("commentLimit") or 10),
        )
        creator_history = self.fetch_creator_style_samples(
            creator_url=payload.get("creatorUrl") or "",
            max_notes=3,
            manual_history=payload.get("manualHistory") or "",
        )
        trend_bundle = self.fetch_relevant_trends(
            target_domain=payload.get("targetDomain") or "旅游攻略/本地生活",
            viral_text=viral_text,
            user_history=creator_history,
            manual_trends=payload.get("manualTrends") or "",
            run_trendradar=bool(payload.get("runTrendradar")),
        )
        inputs = self.normalize_inputs(
            viral_text,
            payload.get("targetDomain") or "旅游攻略/本地生活",
            creator_history,
            payload.get("desiredTone") or "",
            trend_bundle.get("trend_text") or "",
            self.viral_comments_text,
        )
        persona = self.extract_user_persona(
            inputs["target_domain"],
            inputs["user_history_clean"],
            inputs["desired_tone"],
        )
        skeleton = self.extract_viral_skeleton(inputs["viral_text_clean"])
        topics_data = self.brainstorm_topics(persona, skeleton, inputs["trends"])
        return {
            "status": "success",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "persona": persona,
            "viralSkeleton": skeleton,
            "topicOptions": topics_data.get("topic_options", []),
            "trendInsights": trend_bundle,
            "profileForWorkflow": self._profile_for_workflow(persona),
            "skeletonForWorkflow": self._skeleton_for_workflow(skeleton),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }
