import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from backend.settings import MEDIACRAWLER_DIR, TRENDRADAR_DIR, ROOT_DIR
from backend.services.zhihu_crawler import search_and_scrape_zhihu
from backend.services.topic_news import search_topic_news

PIPELINE_VERSION = "2026-06-15-skill-a-merged-account-crawler"
XHS_LOGIN_WAIT_SECONDS = 600
XHS_LOGIN_MIN_VISIBLE_SECONDS = 180
XHS_LOGIN_SETTLE_SECONDS = 8

def _tool_python_cmd(tool_dir, args):
    """Return a runnable Python command on Windows/macOS/Linux.

    The final project may be downloaded without a prebuilt .venv. In that case
    `uv run python ...` is the most portable fallback because the third-party
    tools ship with pyproject.toml/uv.lock.
    """
    tool_dir = Path(tool_dir)
    candidates = [
        Path(ROOT_DIR) / ".venv" / "Scripts" / "python.exe",
        Path(ROOT_DIR) / ".venv" / "bin" / "python",
        tool_dir / ".venv" / "Scripts" / "python.exe",
        tool_dir / ".venv" / "bin" / "python",
    ]
    for item in candidates:
        if item.exists():
            return [str(item), *args]
    if shutil.which("uv") and (tool_dir / "pyproject.toml").exists():
        return ["uv", "run", "python", *args]
    return [sys.executable, *args]

def _mediacrawler_cmd(args):
    return _tool_python_cmd(MEDIACRAWLER_DIR, args)

def _trendradar_cmd(args):
    return _tool_python_cmd(TRENDRADAR_DIR, args)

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
        url_list = json.dumps(urls, ensure_ascii=False)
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

    def _update_xhs_creator_list(self, urls):
        config_path = Path(MEDIACRAWLER_DIR) / "config" / "xhs_config.py"
        config_text = config_path.read_text(encoding="utf-8")
        new_line = f"XHS_CREATOR_ID_LIST = {json.dumps(urls, ensure_ascii=False)}"
        if re.search(r"XHS_CREATOR_ID_LIST\s*=\s*\[.*?\]", config_text, flags=re.DOTALL):
            config_text = re.sub(
                r"XHS_CREATOR_ID_LIST\s*=\s*\[.*?\]",
                new_line,
                config_text,
                flags=re.DOTALL,
            )
        else:
            config_text += "\n" + new_line + "\n"
        config_path.write_text(config_text, encoding="utf-8")

    def _set_xhs_cookies(self, cookie_str):
        config_path = Path(MEDIACRAWLER_DIR) / "config" / "base_config.py"
        config_text = config_path.read_text(encoding="utf-8")
        config_text = re.sub(
            r'COOKIES\s*=\s*".*?"',
            f"COOKIES = {json.dumps(cookie_str or '', ensure_ascii=False)}",
            config_text,
        )
        config_path.write_text(config_text, encoding="utf-8")

    def _run_mediacrawler_detail(self, urls, timeout=720, fetch_comments=False, comment_limit=10):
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
        result = subprocess.run(
            _mediacrawler_cmd(["main.py", "--platform", "xhs", "--lt", "qrcode", "--type", "detail"]),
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
            tail = (result.stderr or result.stdout or "")[-360:]
            raise FileNotFoundError(f"本次 MediaCrawler 没有生成新的 contents JSON。错误片段: {tail}")
        comment_files = self._new_content_files(str(json_dir), before_comment_files, start_ts, pattern="*_comments_*.json")
        return files, comment_files

    def _ensure_xhs_login_ready(self, target_url="https://www.xiaohongshu.com"):
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright

target_url = {json.dumps(target_url or "https://www.xiaohongshu.com", ensure_ascii=False)}
login_wait_seconds = {int(XHS_LOGIN_WAIT_SECONDS)}
settle_seconds = {int(XHS_LOGIN_SETTLE_SECONDS)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

async def is_logged_in(page, ctx, initial_session, allow_existing=False):
    cookies = await ctx.cookies()
    session = next((cookie.get("value") for cookie in cookies if cookie.get("name") == "web_session"), "")
    return bool(session and (allow_existing or session != initial_session))

async def click_login_entry(page):
    selectors = [
        "xpath=//*[normalize-space(text())='登录']",
        "xpath=//*[contains(text(), '登录')]",
        "xpath=//*[contains(@class, 'login') and (self::button or self::div or self::span)]",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.is_visible(timeout=1200):
                await locator.click(timeout=3000)
                return True
        except Exception:
            pass
    return False

async def login_dialog_visible(page):
    selectors = [
        "div.login-container",
        "xpath=//img[contains(@class, 'qrcode')]",
        "xpath=//img[contains(@class, 'qrcode-img')]",
    ]
    for selector in selectors:
        try:
            if await page.locator(selector).first.is_visible(timeout=500):
                return True
        except Exception:
            pass
    return False

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        await page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded", timeout=60000)
        cookies = await ctx.cookies()
        initial_session = next((cookie.get("value") for cookie in cookies if cookie.get("name") == "web_session"), "")

        if initial_session:
            await page.wait_for_timeout(settle_seconds * 1000)
            await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(3000)
            await ctx.close()
            print("__XHS_LOGIN_READY__true")
            return

        if not await is_logged_in(page, ctx, initial_session):
            clicked_login = await click_login_entry(page)
            print(f"__XHS_LOGIN_WAIT__请在弹出的浏览器中完成小红书登录，窗口会保留最多 {{login_wait_seconds}} 秒。", flush=True)
            for elapsed in range(login_wait_seconds):
                if await is_logged_in(page, ctx, initial_session):
                    break
                if clicked_login and elapsed >= 8 and not await login_dialog_visible(page):
                    break
                await page.wait_for_timeout(1000)

        if not await is_logged_in(page, ctx, initial_session, allow_existing=True):
            await page.screenshot(path="xhs_login_timeout.png", full_page=True)
            await ctx.close()
            print("__XHS_LOGIN_READY__false")
            return

        await page.wait_for_timeout(settle_seconds * 1000)
        await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)
        await ctx.close()
        print("__XHS_LOGIN_READY__true")

asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=XHS_LOGIN_WAIT_SECONDS + 120,
        )
        if "__XHS_LOGIN_READY__true" not in result.stdout:
            raise RuntimeError(f"小红书登录未完成或登录态未保存。错误片段: {(result.stderr or result.stdout)[-360:]}")
        self.log("小红书登录态已确认并保存。")

    @staticmethod
    def _is_zhihu_url(url):
        return bool(url) and ("zhihu.com" in url)

    @staticmethod
    def _zhihu_voteup(article):
        try:
            return int(str(article.get("likes", "")).strip())
        except (ValueError, TypeError):
            return -1

    def _fetch_zhihu_viral(self, post_url, manual_viral_text="", top_answers=3):
        # 保留原始链接（含 /answer/<aid>），让 MediaCrawler 既抓该问题的高赞回答，
        # 又能确保把链接里指定的这一条回答抓回来。
        forced_match = re.search(r"/answer/(\d+)", post_url or "")
        forced_answer_id = forced_match.group(1) if forced_match else ""
        self.log(f"正在由 MediaCrawler 拉取知乎爆款: {post_url}")
        if forced_answer_id:
            self.log(f"检测到指定回答 answer/{forced_answer_id}，将抓取该问题高赞回答并确保包含这一条。")
        try:
            result = search_and_scrape_zhihu(post_url)
            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError(result["error"])
            articles = (result or {}).get("articles") or []
            if not articles:
                raise ValueError("知乎抓取无可用正文。")

            # 知乎问题页会抓到多条回答：按赞同数排序挑高赞回答作为分析素材
            answers = [a for a in articles if a.get("format") == "回答"]
            pool = answers or articles
            ranked = sorted(pool, key=self._zhihu_voteup, reverse=True)

            limit = max(1, int(top_answers or 1))
            selected = []
            seen = set()
            forced_art = None
            if forced_answer_id:
                forced_art = next(
                    (a for a in pool if f"/answer/{forced_answer_id}" in (a.get("url") or "")),
                    None,
                )
                if forced_art:
                    selected.append(forced_art)
                    seen.add(forced_art.get("url"))
                else:
                    self.log("⚠️ 未在抓取结果中匹配到链接指定的回答，可能该回答已被折叠/删除。")
            for art in ranked:
                if len(selected) >= limit:
                    break
                url = art.get("url")
                if url in seen:
                    continue
                selected.append(art)
                seen.add(url)

            if len(selected) > 1:
                blocks = []
                for idx, art in enumerate(selected):
                    tag = "（链接指定回答）" if art is forced_art else ""
                    blocks.append(
                        f"【高赞回答{idx + 1}{tag}｜赞同 {art.get('likes', '未知')}】"
                        f"{art.get('title', '')}\n{art.get('content', '')}"
                    )
                text = self.clean_text("【源爆款：知乎问题下的高赞回答合集】\n\n" + "\n\n".join(blocks))
                self.log(
                    f"知乎共抓到 {len(articles)} 条内容，选取 {len(selected)} 条回答作为分析素材"
                    f"{'（已包含链接指定回答）' if forced_art else ''}。"
                )
            else:
                art = selected[0]
                text = self.clean_text(
                    f"【源爆款标题】{art.get('title', '')}\n"
                    f"【赞同数】{art.get('likes', '未知')}\n"
                    f"【源爆款正文】{art.get('content', '')}"
                )
                self.log("MediaCrawler 知乎爆款原文读取成功。")

            if not text:
                raise ValueError("知乎抓取结果标题/正文为空。")
            self.source_info["viral"] = {
                "mode": "zhihu_mediacrawler",
                "url": post_url,
                "contentLength": len(text),
                "answerCount": len(selected),
                "totalArticles": len(articles),
                "topVoteup": selected[0].get("likes", "") if selected else "",
                "forcedAnswerIncluded": bool(forced_art),
                "commentEnabled": False,
                "commentCount": 0,
            }
            return text
        except Exception as e:
            if not manual_viral_text:
                self.log(f"知乎爆款抓取失败，且没有手动爆款文本: {e}")
                raise RuntimeError(f"知乎爆款抓取失败，且没有可用手动爆款文本: {e}") from e
            self.log(f"知乎爆款抓取失败，使用手动爆款文本: {e}")
            self.source_info["viral"] = {
                "mode": "fallback",
                "url": post_url,
                "contentLength": len(manual_viral_text),
                "error": str(e),
                "commentEnabled": False,
                "commentCount": 0,
            }
            return manual_viral_text

    def fetch_viral_source(self, post_url=None, manual_viral_text="", fetch_comments=False, comment_limit=10):
        manual_viral_text = self.clean_text(manual_viral_text)
        self.viral_comments_text = ""
        if not post_url:
            if not manual_viral_text:
                raise ValueError("请在第二步提供爆款笔记链接，或粘贴爆款正文。")
            self.log("未提供爆款链接，使用手动爆款文本。")
            self.source_info["viral"] = {
                "mode": "manual",
                "url": "",
                "contentLength": len(manual_viral_text),
                "commentEnabled": False,
                "commentCount": 0,
            }
            return manual_viral_text

        if self._is_zhihu_url(post_url):
            return self._fetch_zhihu_viral(post_url, manual_viral_text)

        self.log(f"正在由 MediaCrawler 拉取爆款: {post_url}")
        try:
            # CDP 模式下登录与抓取都在同一个真实浏览器会话里完成，无需再单独开 Playwright 窗口登录
            files, comment_files = self._run_mediacrawler_detail(
                [post_url],
                timeout=XHS_LOGIN_WAIT_SECONDS + 240,
                fetch_comments=bool(fetch_comments),
                comment_limit=comment_limit,
            )
            notes = self._load_notes(files[-1])
            text = self._note_to_text(notes[0], prefix_title="【源爆款标题】", prefix_body="【源爆款正文】")
            if not text:
                raise ValueError("MediaCrawler 输出存在，但标题/正文为空。")
            comments = self._load_comment_samples(comment_files, limit=comment_limit) if fetch_comments else []
            if comments:
                self.viral_comments_text = "\n".join([f"- {item}" for item in comments])
                self.log(f"MediaCrawler 爆款一级评论读取成功: {len(comments)} 条。")
            self.log("MediaCrawler 爆款原文读取成功。")
            self.source_info["viral"] = {
                "mode": "mediacrawler",
                "url": post_url,
                "contentLength": len(text),
                "jsonFile": str(files[-1]),
                "commentEnabled": bool(fetch_comments),
                "commentCount": len(comments),
                "commentFile": str(comment_files[-1]) if comment_files else "",
            }
            return text
        except Exception as e:
            if not manual_viral_text:
                self.log(f"MediaCrawler 爆款抓取失败，且没有手动爆款文本: {e}")
                raise RuntimeError(f"爆款笔记抓取失败，且没有可用手动爆款文本: {e}") from e
            self.log(f"MediaCrawler 爆款抓取失败，使用手动爆款文本: {e}")
            self.source_info["viral"] = {
                "mode": "fallback",
                "url": post_url,
                "contentLength": len(manual_viral_text),
                "error": str(e),
                "commentEnabled": bool(fetch_comments),
                "commentCount": 0,
            }
            return manual_viral_text

    def fetch_creator_style_samples(self, creator_url="", max_notes=3, manual_history=""):
        manual_history = self.clean_text(manual_history)
        creator_url = str(creator_url or "").strip().strip("\"'")
        max_notes = max(1, min(int(max_notes or 3), 5))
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
        samples, note_links, mode = [], [], ""
        errors = []

        # 先复用之前稳定的 Web 页面路径：在主页点击卡片，直接读取详情页可见正文。
        try:
            samples, note_links = self._extract_profile_clicked_detail_samples(creator_url, max_notes)
            if samples:
                mode = "profile_clicked_visible"
                self.log(f"主页点击正文账号样本读取成功: {len(samples)} 篇。")
        except Exception as e:
            errors.append(f"主页点击正文失败: {e}")
            self.log(f"主页点击正文账号样本读取失败: {e}")

        # 旧版最稳路径：主页提取详情链接，再用 MediaCrawler detail 模式抓正文。
        try:
            if not samples:
                samples, note_links = self._extract_profile_post_text_samples_via_detail(creator_url, max_notes)
            if samples and not mode:
                mode = "profile_detail_notes"
                self.log(f"主页帖子 detail 正文读取成功: {len(samples)} 篇。")
        except Exception as e:
            errors.append(f"主页帖子 detail 失败: {e}")
            self.log(f"主页帖子 detail 正文读取失败: {e}")

        # 再走 MediaCrawler creator 模式；若小红书接口风控/JSONDecodeError，则继续退回浏览器可见文本抽取。
        try:
            if not samples:
                samples, note_links = self._fetch_creator_samples_via_mediacrawler(creator_url, max_notes)
            if samples and not mode:
                mode = "mediacrawler_profile"
                self.log(f"MediaCrawler creator 账号样本读取成功: {len(samples)} 篇。")
        except Exception as e:
            errors.append(f"MediaCrawler creator 失败: {e}")
            self.log(f"MediaCrawler creator 抓取失败: {e}")

        if not samples:
            try:
                self.log("MediaCrawler creator 未拿到可用正文，改用已登录浏览器页面可见文本提取账号样本。")
                samples, note_links = self._extract_profile_samples_with_playwright(creator_url, max_notes)
                if samples:
                    mode = "playwright_visible_profile"
                    self.log(f"浏览器可见文本账号样本读取成功: {len(samples)} 篇。")
            except Exception as e:
                errors.append(f"浏览器可见文本提取失败: {e}")
                self.log(f"浏览器可见文本账号样本提取失败: {e}")

        if samples:
            self.source_info["creator"] = {
                "mode": mode,
                "url": creator_url,
                "sampleCount": len(samples),
                "noteLinks": note_links,
                "contentLength": sum(len(s) for s in samples),
            }
            return "\n\n".join(samples)

        err_msg = "；".join(errors) or "未抽到可用标题/正文"
        if not manual_history:
            self.log(f"账号样本抓取失败，且没有手动账号样本: {err_msg}")
            raise RuntimeError(f"账号主页抓取失败，且没有可用手动账号样本: {err_msg}")
        self.log(f"账号样本抓取失败，使用手动账号历史: {err_msg}")
        self.source_info["creator"] = {
            "mode": "fallback",
            "url": creator_url,
            "sampleCount": 1 if manual_history else 0,
            "contentLength": len(manual_history),
            "error": err_msg,
        }
        return manual_history

    def _fetch_creator_samples_via_mediacrawler(self, creator_url, max_notes):
        """直接用主页链接走 MediaCrawler 的 creator 模式。已开启 CDP 模式（连本机真实浏览器，
        自动探测 Chrome/Edge），登录与抓取都在真实浏览器里完成，规避小红书风控（扫码墙/登录判定失败）。"""
        self.log("使用 MediaCrawler creator 模式（CDP 真实浏览器，自动用 Chrome/Edge）按主页链接抓取该账号帖子。")
        files = self._run_mediacrawler_creator(creator_url, max_notes)
        notes = []
        for file_path in files:
            try:
                notes.extend(self._load_notes(file_path))
            except Exception:
                continue

        samples = []
        for note in notes:
            if len(samples) >= max_notes:
                break
            text = self._note_to_text(note, prefix_title="标题：", prefix_body="正文：")
            if len(text) >= 20:
                samples.append(text[:3000])
        return [f"【账号样本{idx + 1}】\n{text}" for idx, text in enumerate(samples)], [creator_url]

    def _run_mediacrawler_creator(self, creator_url, max_notes, timeout=None):
        if not Path(MEDIACRAWLER_DIR).exists():
            raise FileNotFoundError(f"MediaCrawler 目录不存在: {MEDIACRAWLER_DIR}")
        timeout = timeout or (XHS_LOGIN_WAIT_SECONDS + 240)
        self._update_xhs_creator_list([creator_url])
        self._set_xhs_comment_config(enabled=False)
        json_dir = Path(MEDIACRAWLER_DIR) / "data" / "xhs" / "json"
        before_files = set(glob.glob(str(json_dir / "*_contents_*.json")))
        start_ts = time.time()
        env = os.environ.copy()
        env["MPLBACKEND"] = "Agg"
        env["PYTHONIOENCODING"] = "utf-8"
        # CDP 模式 + 二维码登录：首次会在真实浏览器(Chrome/Edge)弹出二维码，登录态持久化到 cdp_xhs_user_data_dir 复用
        result = subprocess.run(
            _mediacrawler_cmd(["main.py", "--platform", "xhs", "--lt", "qrcode", "--type", "creator"]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=timeout,
        )
        if result.returncode != 0:
            self.log(f"MediaCrawler creator 返回非 0 状态。错误片段: {result.stderr[-260:]}")
        files = self._new_content_files(str(json_dir), before_files, start_ts)
        if not files:
            combined = (result.stderr or "") + (result.stdout or "")
            tail = combined[-360:]
            if "JSONDecodeError" in combined or "Verifytype" in combined or "CAPTCHA" in combined:
                raise FileNotFoundError(
                    "小红书接口未返回有效数据（JSONDecodeError/风控验证）。"
                    "若刚才弹出过二维码，请确认已用手机小红书 App 扫码登录；"
                    "若已登录仍失败，多为小红书签名/风控拦截，建议改用「手动粘贴账号样本」。"
                    f"错误片段: {tail}"
                )
            raise FileNotFoundError(f"MediaCrawler creator 未生成 contents JSON。错误片段: {tail}")
        return files

    def _get_xhs_web_session(self, target_url="https://www.xiaohongshu.com"):
        """打开持久化浏览器，确保登录，并返回 web_session cookie（一次登录拿会话）。"""
        login_wait_seconds = XHS_LOGIN_WAIT_SECONDS
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright

target_url = {json.dumps(target_url or "https://www.xiaohongshu.com", ensure_ascii=False)}
login_wait_seconds = {int(login_wait_seconds)}
settle_seconds = {int(XHS_LOGIN_SETTLE_SECONDS)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

async def web_session(ctx):
    cookies = await ctx.cookies()
    return next((c.get("value") for c in cookies if c.get("name") == "web_session"), "")

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1400, "height": 900}},
        )
        page = await ctx.new_page()
        await page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded", timeout=60000)
        session = await web_session(ctx)
        if not session:
            print(f"__XHS_LOGIN_WAIT__请在弹出的浏览器中完成小红书扫码登录，最多等待 {{login_wait_seconds}} 秒。", flush=True)
            for _ in range(login_wait_seconds):
                session = await web_session(ctx)
                if session:
                    break
                await page.wait_for_timeout(1000)
        if session:
            try:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
            await page.wait_for_timeout(settle_seconds * 1000)
        try:
            await ctx.close()
        except Exception:
            pass
        print("__XHS_WEB_SESSION__" + (session or ""))

asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=login_wait_seconds + 120,
        )
        marker = "__XHS_WEB_SESSION__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"获取小红书登录态失败。错误片段: {(result.stderr or result.stdout)[-300:]}")
        return marker_line[len(marker):].strip()

    def _extract_profile_clicked_detail_samples(self, creator_url, max_notes=3):
        login_loops = max(12, min(int(XHS_LOGIN_WAIT_SECONDS // 5), 36))
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright

creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
login_loops = {int(login_loops)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

async def wait_login_if_needed(page, target_url):
    login_keywords = ["手机号登录", "登录后推荐", "获取验证码", "微信扫码", "扫码登录", "用户协议", "隐私政策"]
    saw_login = False
    for _ in range(login_loops):
        try:
            body = await page.locator("body").inner_text(timeout=3000)
        except Exception:
            body = ""
        if not any(word in body for word in login_keywords):
            if saw_login:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(3000)
            return
        saw_login = True
        print("__XHS_WAIT_LOGIN__检测到小红书登录页，请在浏览器里扫码/登录。", flush=True)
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
        await page.wait_for_timeout(4000)
        await wait_login_if_needed(page, creator_url)

        card_locator = page.locator('section.note-item, .note-item, [class*=note-item], a[href*="/explore/"]')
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
        for idx in range(min(count, max_notes + 5, 10)):
            if len(results) >= max_notes:
                break
            try:
                card = card_locator.nth(idx)
                await card.scroll_into_view_if_needed(timeout=3000)
                await page.wait_for_timeout(200)
                await card.click(timeout=6000)
                await page.wait_for_timeout(2800)
                parts = []
                for selector in selectors:
                    try:
                        texts = await page.locator(selector).all_inner_texts(timeout=1000)
                        parts.extend(texts)
                    except Exception:
                        pass
                body = await page.locator("body").inner_text(timeout=5000)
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
                    await page.go_back(wait_until="domcontentloaded", timeout=10000)
                    await page.wait_for_timeout(800)
                except Exception:
                    try:
                        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
                        await page.wait_for_timeout(800)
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
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=min(XHS_LOGIN_WAIT_SECONDS + 90, 300),
        )
        marker = "__XHS_PROFILE_CLICKED_DETAILS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"主页帖子点击正文读取失败。错误片段: {(result.stderr or result.stdout)[-360:]}")

        samples = []
        links = []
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
            links.append(item.get("url") or creator_url)
            samples.append(f"【账号主页帖子样本{len(samples) + 1}｜主页点击正文】\n{text}")
            if len(samples) >= max_notes:
                break
        if not samples:
            raise RuntimeError("主页卡片可点击，但没有读取到可用帖子正文。")
        return samples, links[:len(samples)]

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
            "互联网举报中心",
            "关于我们",
            "当前笔记暂时无法浏览",
            "请打开小红书App扫码查看",
            "请打开小红书 App 扫码查看",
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
        markers = ["当前笔记暂时无法浏览", "请打开小红书App扫码查看", "请打开小红书 App 扫码查看", "沪ICP备", "营业执照", "返回首页"]
        hit_count = sum(1 for marker in markers if marker in (text or ""))
        return hit_count >= 2

    def _extract_profile_samples_with_playwright(self, creator_url, max_notes=3):
        login_wait_seconds = XHS_LOGIN_WAIT_SECONDS
        script = f"""
import asyncio, json, re
from pathlib import Path
from playwright.async_api import async_playwright

creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
candidate_limit = {int(max(max_notes * 6, 12))}
login_wait_seconds = {int(login_wait_seconds)}
settle_seconds = {int(XHS_LOGIN_SETTLE_SECONDS)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

def clean_text(text):
    text = re.sub(r"\\s+", "\\n", text or "")
    lines = []
    seen = set()
    blacklist = ("打开小红书", "扫码", "登录", "验证码", "隐私", "用户协议", "发现更多", "相关推荐", "首页", "购物")
    for line in [x.strip() for x in text.splitlines() if x.strip()]:
        if len(line) < 2 or line in seen:
            continue
        if any(word in line for word in blacklist):
            continue
        seen.add(line)
        lines.append(line)
    return "\\n".join(lines[:80])

async def current_session(ctx):
    cookies = await ctx.cookies()
    return next((cookie.get("value") for cookie in cookies if cookie.get("name") == "web_session"), "")

async def click_login_entry(page):
    selectors = [
        "xpath=//*[normalize-space(text())='登录']",
        "xpath=//*[contains(text(), '登录')]",
        "xpath=//*[contains(@class, 'login') and (self::button or self::div or self::span)]",
        "text=登录",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.is_visible(timeout=1200):
                await locator.click(timeout=3000)
                return True
        except Exception:
            pass
    return False

async def login_dialog_visible(page):
    selectors = [
        "div.login-container",
        "xpath=//img[contains(@class, 'qrcode')]",
        "xpath=//img[contains(@class, 'qrcode-img')]",
    ]
    for selector in selectors:
        try:
            if await page.locator(selector).first.is_visible(timeout=500):
                return True
        except Exception:
            pass
    return False

async def extract_links(page):
    return await page.evaluate('''(maxNotes) => {{
        const out = [];
        const seen = new Set();
        const push = (id, token) => {{
            if (!id || seen.has(id)) return;
            seen.add(id);
            let url = 'https://www.xiaohongshu.com/explore/' + id;
            if (token) url += '?xsec_token=' + token + '&xsec_source=pc_user';
            out.push(url);
        }};
        try {{
            const st = window.__INITIAL_STATE__;
            const notes = st && st.user && st.user.notes;
            const flat = [];
            if (Array.isArray(notes)) {{
                notes.forEach(n => Array.isArray(n) ? n.forEach(x => flat.push(x)) : flat.push(n));
            }}
            flat.forEach(item => {{
                const id = item && (item.id || item.noteId || (item.note && item.note.noteId));
                const token = item && (item.xsecToken || (item.note && item.note.xsecToken));
                if (id && token) push(id, token);
            }});
        }} catch (e) {{}}
        const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a.cover[href]'));
        const hrefs = anchors.map(a => a.href).filter(h => h && h.includes('/explore/'));
        [...hrefs.filter(h => h.includes('xsec_token')), ...hrefs.filter(h => !h.includes('xsec_token'))].forEach(h => {{
            const m = h.match(/\\/explore\\/([0-9a-zA-Z]+)/);
            const tm = h.match(/xsec_token=([^&]+)/);
            if (m) push(m[1], tm ? tm[1] : '');
        }});
        return out.slice(0, maxNotes);
    }}''', candidate_limit)

async def extract_profile_cards(page):
    return await page.evaluate('''(maxNotes) => {{
        const clean = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
        const out = [];
        const seen = new Set();
        const nodes = Array.from(document.querySelectorAll('section.note-item, .note-item, a[href*="/explore/"], a.cover[href]'));
        for (const node of nodes) {{
            const parts = [node.innerText || ''];
            if (node.parentElement) parts.push(node.parentElement.innerText || '');
            if (node.parentElement && node.parentElement.parentElement) parts.push(node.parentElement.parentElement.innerText || '');
            const text = clean(parts.sort((a, b) => b.length - a.length)[0] || '');
            if (!text || text.length < 4) continue;
            if (/登录|扫码|验证码|隐私政策|用户协议|打开小红书/.test(text)) continue;
            const key = text.slice(0, 80);
            if (seen.has(key)) continue;
            seen.add(key);
            out.push(text.slice(0, 800));
            if (out.length >= maxNotes) break;
        }}
        return out;
    }}''', max_notes)

async def extract_from_note(page):
    return await page.evaluate('''() => {{
        const pickText = (selectors) => {{
            for (const selector of selectors) {{
                const node = document.querySelector(selector);
                const text = node && (node.innerText || node.textContent || '').trim();
                if (text) return text;
            }}
            return '';
        }};
        const title = pickText(['#detail-title', '.title', '[class*="title"]'])
            || document.querySelector('meta[property="og:title"]')?.content
            || document.title
            || '';
        const desc = pickText(['#detail-desc', '.desc', '.note-content', '[class*="content"]', '[class*="desc"]'])
            || document.querySelector('meta[name="description"]')?.content
            || document.body.innerText
            || '';
        return {{ title, desc, body: document.body.innerText || '' }};
    }}''')

def is_blocked_note_page(data):
    combined = "\\n".join([data.get("title", ""), data.get("desc", ""), data.get("body", "")])
    blocked_markers = (
        "当前笔记暂时无法浏览",
        "请打开小红书App扫码查看",
        "请打开小红书 App 扫码查看",
        "小红书如何扫码",
        "返回首页",
    )
    return any(marker in combined for marker in blocked_markers)

async def wait_for_profile_links(page, ctx, initial_session):
    for _ in range(45):
        links = await extract_links(page)
        if links:
            return links
        await page.wait_for_timeout(1000)
    clicked_login = await click_login_entry(page)
    print(f"__XHS_PROFILE_WAIT__已打开目标账号主页，请在该页面完成小红书登录，最多等待 {{login_wait_seconds}} 秒。", flush=True)
    for elapsed in range(login_wait_seconds):
        links = await extract_links(page)
        if links:
            return links
        session = await current_session(ctx)
        if session and session != initial_session:
            await page.wait_for_timeout(settle_seconds * 1000)
            await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        if clicked_login and elapsed >= 8 and not await login_dialog_visible(page):
            await page.wait_for_timeout(settle_seconds * 1000)
            await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
            links = await extract_links(page)
            if links:
                return links
        await page.wait_for_timeout(1000)
    return []

async def main():
    result = {{"links": [], "sampleLinks": [], "samples": [], "skippedBlocked": []}}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        initial_session = await current_session(ctx)
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(3000)
        links = await wait_for_profile_links(page, ctx, initial_session)
        result["links"] = links[:candidate_limit]
        result["profileCards"] = await extract_profile_cards(page)

        for url in result["links"]:
            if len(result["samples"]) >= max_notes:
                break
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(6000)
                data = await extract_from_note(page)
                if is_blocked_note_page(data):
                    result["skippedBlocked"].append(url)
                    print("__XHS_NOTE_BLOCKED__" + url, flush=True)
                    continue
                title = clean_text(data.get("title", "")).split("\\n")[0] if data.get("title") else ""
                desc = clean_text(data.get("desc") or data.get("body") or "")
                text = "\\n".join([part for part in [f"标题：{{title}}" if title else "", f"正文：{{desc}}" if desc else ""] if part])
                if len(text) >= 20:
                    result["samples"].append(text[:3000])
                    result["sampleLinks"].append(url)
            except Exception as exc:
                print("__XHS_NOTE_EXTRACT_ERROR__" + str(exc), flush=True)

        if not result["samples"]:
            try:
                await page.screenshot(path="xhs_profile_extract_failed.png", full_page=True)
            except Exception:
                pass
        try:
            await ctx.close()
        except Exception:
            pass
    print("__XHS_PROFILE_SAMPLES__" + json.dumps(result, ensure_ascii=False))

asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=login_wait_seconds + 240,
        )
        marker = "__XHS_PROFILE_SAMPLES__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"已登录浏览器抽取账号主页失败。错误片段: {(result.stderr or result.stdout)[-480:]}")
        data = json.loads(marker_line[len(marker):])
        samples = data.get("samples", [])[:max_notes]
        links = (data.get("sampleLinks") or data.get("links", []))[:max_notes]
        skipped = data.get("skippedBlocked", [])
        if skipped:
            self.log(f"跳过 Web 端不可浏览的小红书笔记: {len(skipped)} 篇。")
        if not samples:
            profile_cards = [str(item).strip() for item in data.get("profileCards", []) if str(item).strip()]
            if profile_cards:
                self.log("帖子正文不可浏览，使用主页可见卡片摘要作为弱风格样本。")
                samples = [f"主页可见卡片摘要：\n{text}" for text in profile_cards[:max_notes]]
                links = (data.get("links", []) or [creator_url])[:max_notes]
        return [f"【账号样本{idx + 1}】\n{text}" for idx, text in enumerate(samples)], links

    def _extract_note_samples_with_playwright(self, note_links, max_notes=3):
        script = f"""
import asyncio, json, re
from pathlib import Path
from playwright.async_api import async_playwright

note_links = {json.dumps(note_links, ensure_ascii=False)}
max_notes = {int(max_notes)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

def clean_text(text):
    text = re.sub(r"\\s+", "\\n", text or "")
    lines = []
    seen = set()
    blacklist = ("打开小红书", "扫码", "登录", "验证码", "隐私", "用户协议", "发现更多", "相关推荐")
    for line in [x.strip() for x in text.splitlines() if x.strip()]:
        if len(line) < 2 or line in seen:
            continue
        if any(word in line for word in blacklist):
            continue
        seen.add(line)
        lines.append(line)
    return "\\n".join(lines[:80])

async def extract_from_page(page):
    return await page.evaluate('''() => {{
        const pickText = (selectors) => {{
            for (const selector of selectors) {{
                const node = document.querySelector(selector);
                const text = node && (node.innerText || node.textContent || '').trim();
                if (text) return text;
            }}
            return '';
        }};
        const title = pickText([
            '#detail-title',
            '.title',
            '[class*="title"]',
            'meta[property="og:title"]'
        ]) || document.querySelector('meta[property="og:title"]')?.content || document.title || '';
        const desc = pickText([
            '#detail-desc',
            '.desc',
            '.note-content',
            '[class*="content"]',
            '[class*="desc"]'
        ]) || document.querySelector('meta[name="description"]')?.content || document.body.innerText || '';
        return {{ title, desc, body: document.body.innerText || '' }};
    }}''')

async def main():
    samples = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        for url in note_links:
            if len(samples) >= max_notes:
                break
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(6000)
                data = await extract_from_page(page)
                title = clean_text(data.get("title", "")).split("\\n")[0] if data.get("title") else ""
                desc = clean_text(data.get("desc") or data.get("body") or "")
                text = "\\n".join([part for part in [f"标题：{{title}}" if title else "", f"正文：{{desc}}" if desc else ""] if part])
                if len(text) >= 20:
                    samples.append(text[:3000])
            except Exception as exc:
                print("__XHS_NOTE_EXTRACT_ERROR__" + str(exc), flush=True)
        await ctx.close()
    print("__XHS_NOTE_SAMPLES__" + json.dumps(samples, ensure_ascii=False))

asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=240,
        )
        marker = "__XHS_NOTE_SAMPLES__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"已登录浏览器直接抽取帖子也失败。错误片段: {(result.stderr or result.stdout)[-360:]}")
        samples = json.loads(marker_line[len(marker):])[:max_notes]
        self.log(f"已登录浏览器直接抽取帖子样本成功: {len(samples)} 篇。")
        return [f"【账号样本{idx + 1}】\n{text}" for idx, text in enumerate(samples)]

    def _extract_xhs_note_id(self, url):
        match = re.search(r"/explore/([0-9A-Za-z]+)", str(url or ""))
        return match.group(1) if match else ""

    def _find_note_in_list_by_id(self, notes, note_id):
        note_id = str(note_id or "")
        if not note_id:
            return None
        for note in notes or []:
            item_id = str(note.get("note_id") or note.get("id") or note.get("noteId") or "")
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
                    item_id = str(note.get("note_id") or note.get("id") or note.get("noteId") or "")
                    if item_id == note_id:
                        return note, file_path
            except Exception:
                continue
        return None

    def _extract_profile_post_text_samples_via_detail(self, creator_url, max_notes=3):
        links = self._extract_profile_note_links(creator_url, max_notes)
        if not links:
            raise RuntimeError("主页没有提取到可用帖子链接。")
        self.log(f"主页帖子链接提取成功: {len(links)} 条；将用 MediaCrawler detail 读取前 {max_notes} 篇正文。")

        notes = []
        try:
            files, _ = self._run_mediacrawler_detail(
                links[:max_notes],
                timeout=180,
                fetch_comments=False,
                comment_limit=1,
            )
            for file_path in files:
                notes.extend(self._load_notes(file_path))
        except Exception as e:
            self.log(f"MediaCrawler detail 抓取主页帖子失败，尝试同 note_id 历史缓存: {e}")

        samples = []
        sample_links = []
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
                continue

            item_id = str(note.get("note_id") or note.get("id") or note_id)
            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            text = self._note_to_text(note, prefix_title="标题：", prefix_body="正文：")
            if text and len(text) >= 20:
                samples.append(f"【账号样本{len(samples) + 1}｜MediaCrawler detail】\n{text[:3000]}")
                sample_links.append(link)
            if len(samples) >= max_notes:
                break

        if not samples:
            try:
                visible_samples = self._extract_note_samples_with_playwright(links[:max_notes], max_notes=max_notes)
                if visible_samples:
                    return visible_samples, links[:len(visible_samples)]
            except Exception as e:
                self.log(f"帖子页面可见文本兜底失败: {e}")
            raise RuntimeError("未读取到主页帖子正文。")
        return samples, sample_links

    def _extract_profile_note_links(self, creator_url, max_notes):
        login_wait_seconds = 600
        script = f"""
import asyncio, json
from pathlib import Path
from playwright.async_api import async_playwright
creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
login_wait_seconds = {int(login_wait_seconds)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()

async def is_logged_in(page, ctx, initial_session, allow_existing=False):
    cookies = await ctx.cookies()
    session = next((cookie.get("value") for cookie in cookies if cookie.get("name") == "web_session"), "")
    return bool(session and (allow_existing or session != initial_session))

async def click_login_entry(page):
    selectors = [
        "xpath=//*[normalize-space(text())='登录']",
        "xpath=//*[contains(text(), '登录')]",
        "xpath=//*[contains(@class, 'login') and (self::button or self::div or self::span)]",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.is_visible(timeout=1200):
                await locator.click(timeout=3000)
                return True
        except Exception:
            pass
    return False

async def login_dialog_visible(page):
    selectors = [
        "div.login-container",
        "xpath=//img[contains(@class, 'qrcode')]",
        "xpath=//img[contains(@class, 'qrcode-img')]",
    ]
    for selector in selectors:
        try:
            if await page.locator(selector).first.is_visible(timeout=500):
                return True
        except Exception:
            pass
    return False

async def extract_links(page):
    return await page.evaluate('''(maxNotes) => {{
        const out = [];
        const seen = new Set();
        const push = (id, token) => {{
            if (!id || seen.has(id)) return;
            seen.add(id);
            let url = 'https://www.xiaohongshu.com/explore/' + id;
            if (token) url += '?xsec_token=' + token + '&xsec_source=pc_user';
            out.push(url);
        }};
        // 1) 优先从 __INITIAL_STATE__ 拿 noteId + xsecToken（带签名，MediaCrawler 才能抓到）
        try {{
            const st = window.__INITIAL_STATE__;
            const notes = st && st.user && st.user.notes;
            const flat = [];
            if (Array.isArray(notes)) {{
                notes.forEach(n => Array.isArray(n) ? n.forEach(x => flat.push(x)) : flat.push(n));
            }}
            flat.forEach(item => {{
                const id = item && (item.id || item.noteId || (item.note && item.note.noteId));
                const token = item && (item.xsecToken || (item.note && item.note.xsecToken));
                if (id && token) push(id, token);
            }});
        }} catch (e) {{}}
        // 2) 回退：从锚点的完整 href 取，优先带 xsec_token 的
        const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a.cover[href]'));
        const hrefs = anchors.map(a => a.href).filter(h => h && h.includes('/explore/'));
        const withToken = hrefs.filter(h => h.includes('xsec_token'));
        const without = hrefs.filter(h => !h.includes('xsec_token'));
        [...withToken, ...without].forEach(h => {{
            const m = h.match(/\\/explore\\/([0-9a-zA-Z]+)/);
            const tm = h.match(/xsec_token=([^&]+)/);
            if (m) push(m[1], tm ? tm[1] : '');
        }});
        return out.slice(0, maxNotes);
    }}''', max_notes)

async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        await page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded", timeout=60000)
        cookies = await ctx.cookies()
        initial_session = next((cookie.get("value") for cookie in cookies if cookie.get("name") == "web_session"), "")

        if initial_session:
            await page.wait_for_timeout({int(XHS_LOGIN_SETTLE_SECONDS)} * 1000)
            await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
            links = []
            for _ in range(20):
                links = await extract_links(page)
                if links:
                    await ctx.close()
                    print("__XHS_PROFILE_LINKS__" + json.dumps(links, ensure_ascii=False))
                    return
                await page.wait_for_timeout(1000)
            await page.goto("https://www.xiaohongshu.com", wait_until="domcontentloaded", timeout=60000)

        if not await is_logged_in(page, ctx, initial_session):
            clicked_login = await click_login_entry(page)
            print(f"__XHS_PROFILE_WAIT__请在弹出的浏览器里完成小红书登录，最多等待 {{login_wait_seconds}} 秒。", flush=True)
            for elapsed in range(login_wait_seconds):
                if await is_logged_in(page, ctx, initial_session):
                    break
                if clicked_login and elapsed >= 8 and not await login_dialog_visible(page):
                    break
                await page.wait_for_timeout(1000)

        await page.wait_for_timeout({int(XHS_LOGIN_SETTLE_SECONDS)} * 1000)
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        links = []
        for _ in range(60):
            links = await extract_links(page)
            if links:
                break
            await page.wait_for_timeout(1000)
        if not links:
            try:
                await page.screenshot(path="xhs_profile_login_timeout.png", full_page=True)
            except Exception:
                pass
        try:
            await ctx.close()
        except Exception:
            pass
        print("__XHS_PROFILE_LINKS__" + json.dumps(links, ensure_ascii=False))
asyncio.run(main())
"""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        result = subprocess.run(
            _mediacrawler_cmd(["-c", script]),
            cwd=MEDIACRAWLER_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            env=env,
            timeout=login_wait_seconds + 90,
        )
        marker = "__XHS_PROFILE_LINKS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从主页提取到帖子链接。错误片段: {result.stderr[-260:]}")
        return json.loads(marker_line[len(marker):])[:max_notes]

    def update_latest_trends(self):
        self.log("正在触发 TrendRadar 更新热点库。")
        try:
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["MPLBACKEND"] = "Agg"
            env["DOCKER_CONTAINER"] = "true"
            result = subprocess.run(
                _trendradar_cmd(["-m", "trendradar"]),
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

    def _trend_db_files(self):
        paths = []
        paths.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "news" / "*.db")))
        paths.extend(glob.glob(str(Path(TRENDRADAR_DIR) / "output" / "sqlite" / "*.db")))
        return sorted(set(paths), key=os.path.getmtime)

    def fetch_trends(self, manual_trends="", run_trendradar=False):
        manual_trends = self.clean_text(manual_trends)
        if run_trendradar:
            self.update_latest_trends()
        try:
            db_files = self._trend_db_files()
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

    def fetch_relevant_trends(self, target_domain="", viral_text="", user_history="", manual_trends="", run_trendradar=False, exclude_titles=None, page_size=8, use_domain_search=True):
        manual_trends = self.clean_text(manual_trends)
        if run_trendradar or not self._trend_db_files():
            if not run_trendradar:
                self.log("未检测到 TrendRadar 本地热点库，首次自动更新一次。")
            self.update_latest_trends()

        exclude_set = {self.clean_text(t).strip() for t in (exclude_titles or []) if t and str(t).strip()}
        page_size = max(1, int(page_size or 8))

        candidates = []
        latest_db = ""
        search_count = 0

        # 1) 直接按账号领域主动搜索近期热点（综合热榜往往覆盖不到垂类，这是主来源）
        if use_domain_search and (target_domain or user_history):
            try:
                queries = self._generate_trend_queries(target_domain, user_history)
                domain_candidates = self._search_domain_candidates(queries)
                search_count = len(domain_candidates)
                candidates.extend(domain_candidates)
            except Exception as e:
                self.log(f"领域热点检索失败，将仅用综合热榜兜底: {e}")

        # 2) 综合热榜（TrendRadar）作为补充来源
        try:
            tr_candidates, latest_db = self._read_trend_candidates(limit=400)
            candidates.extend(tr_candidates)
        except Exception as e:
            self.log(f"TrendRadar 候选热点读取失败: {e}")

        if manual_trends:
            for idx, line in enumerate([x.strip("- 　\t") for x in manual_trends.splitlines() if x.strip()]):
                candidates.append({
                    "title": line,
                    "platformId": "manual",
                    "platformName": "手动补充",
                    "rank": idx + 1,
                    "url": "",
                })

        # 去重 + 排除前端已展示过的热点（用于“换一批”翻页）
        fresh = []
        seen = set()
        for item in candidates:
            title = (item.get("title") or "").strip()
            if not title or title in seen:
                continue
            seen.add(title)
            if title in exclude_set:
                continue
            fresh.append(item)

        ranked = self._rank_trends_semantic(fresh, target_domain, viral_text, user_history)
        relevant = ranked[:page_size]
        recommended = [item for item in relevant if item["score"] >= 1.4][:5]
        has_more = len(fresh) > page_size

        trend_text = self._format_trends_for_prompt(recommended)
        self.source_info["trends"] = {
            "mode": "domain_search_llm_rank",
            "dbFile": latest_db,
            "candidateCount": len(candidates),
            "domainSearchCount": search_count,
            "freshCount": len(fresh),
            "excludedCount": len(exclude_set),
            "displayCount": len(relevant),
            "recommendedCount": len(recommended),
        }
        self.log(
            f"热点筛选完成: 领域检索 {search_count} 条 + 综合热榜，合计候选 {len(candidates)} 条，"
            f"去重排除后 {len(fresh)} 条，展示 {len(relevant)} 条，"
            f"高/中相关 {len([x for x in relevant if x['score'] >= 1.4])} 条，是否还有更多: {has_more}。"
        )
        return {
            "trend_text": trend_text,
            "items": relevant,
            "recommended_items": recommended,
            "db_file": latest_db,
            "candidate_count": len(candidates),
            "fresh_count": len(fresh),
            "excluded_count": len(exclude_set),
            "has_more": has_more,
        }

    def _generate_trend_queries(self, target_domain="", user_history="", max_queries=3):
        """根据账号定位生成"用于检索该领域近期热点"的搜索词。"""
        domain = self.clean_text(target_domain)
        parts = [p for p in re.split(r"[/,，、\s|｜]+", domain) if len(p) >= 2][:2]
        base = parts[0] if parts else domain
        fallback = [q for q in [base, f"{base} 最新", f"{base} 热点"] if q.strip()][:max_queries]

        if self.config.get("provider", "mock") == "mock":
            return fallback or ["热点"]
        try:
            prompt = (
                "你在帮一个内容账号找'当下值得写的领域热点'。下面是账号定位和历史内容样本。\n"
                f"【账号定位】{domain or '未提供'}\n"
                f"【历史内容样本】{self.clean_text(user_history)[:400] or '未提供'}\n\n"
                f"请给出 {max_queries} 个最适合在新闻/搜索引擎里检索该领域近期热点的中文搜索词，"
                "要具体、贴近该账号读者关心的方向，不要太泛。只输出 JSON：{\"queries\":[\"词1\",\"词2\"]}"
            )
            data = self._call_llm_json(prompt)
            queries = data.get("queries") if isinstance(data, dict) else None
            queries = [self.clean_text(q) for q in (queries or []) if self.clean_text(q)]
            queries = queries[:max_queries] or fallback
            self.log(f"领域热点检索词: {', '.join(queries)}")
            return queries
        except Exception as e:
            self.log(f"领域检索词生成失败，使用启发式词: {e}")
            return fallback or ["热点"]

    def _search_domain_candidates(self, queries, per_query=6):
        """对每个检索词调用新闻搜索，汇总成候选热点（来源天然贴合账号领域）。"""
        candidates = []
        seen = set()
        rank = 1
        for query in queries:
            try:
                bundle = search_topic_news(query, per_query)
            except Exception as e:
                self.log(f"领域热点检索失败({query}): {e}")
                continue
            for item in (bundle.get("items") or []):
                title = (item.get("title") or "").strip()
                if not title or title in seen:
                    continue
                seen.add(title)
                candidates.append({
                    "title": title,
                    "platformId": "search",
                    "platformName": item.get("source") or "联网搜索",
                    "rank": rank,
                    "url": item.get("url") or "",
                    "snippet": item.get("snippet") or "",
                })
                rank += 1
        self.log(f"按账号领域检索到 {len(candidates)} 条候选热点（{len(queries)} 个检索词）。")
        return candidates

    def _read_trend_candidates(self, limit=160):
        candidates = []
        db_files = self._trend_db_files()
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
            matched = []
            score = 0.0
            lower_title = title.lower()
            for keyword, weight in keywords.items():
                if keyword and keyword.lower() in lower_title:
                    matched.append(keyword)
                    score += weight

            rank = int(item.get("rank") or 999)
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
                "score": round(score, 2),
                "fitLevel": fit_level,
                "matchedKeywords": matched[:8],
                "reason": self._trend_reason(fit_level, matched),
                "usageSuggestion": self._trend_usage_suggestion(title, target_domain, fit_level, matched),
            })

        ranked.sort(key=lambda x: (x["score"], -max(1, 120 - x["rank"])), reverse=True)
        return ranked

    def _rank_trends_semantic(self, candidates, target_domain="", viral_text="", user_history=""):
        """优先用 LLM 做语义相关性筛选；mock 或 LLM 失败时回退到规则匹配。"""
        if not candidates:
            return []
        if self.config.get("provider", "mock") != "mock":
            try:
                ranked = self._llm_rank_trends(candidates, target_domain, viral_text, user_history)
                if ranked:
                    self.log(f"LLM 语义筛选完成，命中 {len(ranked)} 条相关热点。")
                    return ranked
                self.log("LLM 语义筛选未返回结果，回退规则匹配。")
            except Exception as e:
                self.log(f"LLM 语义筛选失败，回退规则匹配: {e}")
        return self._rank_trends(candidates, target_domain, viral_text, user_history)

    def _llm_rank_trends(self, candidates, target_domain="", viral_text="", user_history="", max_pick=12):
        """把候选热点标题交给 LLM，按与账号的语义相关度挑选并排序。"""
        pool = candidates[:120]
        lines = []
        for idx, item in enumerate(pool):
            platform = item.get("platformName") or item.get("platformId") or ""
            snippet = (item.get("snippet") or "").strip()
            snippet_part = f" — {snippet[:60]}" if snippet else ""
            lines.append(f"{idx}\t[{platform}] {item.get('title', '')}{snippet_part}")
        candidate_block = "\n".join(lines)

        account_block = (
            f"【目标赛道/定位】{self.clean_text(target_domain) or '未提供'}\n"
            f"【账号历史内容样本】{self.clean_text(user_history)[:600] or '未提供'}\n"
            f"【正在仿写的爆款（可选）】{self.clean_text(viral_text)[:300] or '无'}"
        )

        prompt = (
            "你是资深的内容选题策划。下面是某个账号的定位画像，以及一批今天的全网热点标题（已编号）。\n"
            "请判断每条热点和这个账号的【语义相关度】——不是看字面是否出现相同的词，而是判断："
            "这个账号的目标读者会不会关心这条热点、账号能不能自然地把它写成符合自身定位的内容。\n\n"
            f"{account_block}\n\n"
            f"【候选热点（编号\\t[来源] 标题 — 摘要）】\n{candidate_block}\n\n"
            f"请从中挑出与该账号最相关的最多 {max_pick} 条，按相关度从高到低排序。"
            "宁缺毋滥但至少给出可用的几条；如果确实都不强相关，也按相对最相关的顺序给出，并如实标注等级。\n"
            "只输出如下 JSON，不要解释：\n"
            '{"picks":[{"index":0,"fitLevel":"高相关|中相关|弱相关",'
            '"reason":"为什么和这个账号相关（一句话）","usageSuggestion":"如何在该账号下使用这条热点（一句话）"}]}'
        )

        data = self._call_llm_json(prompt)
        picks = data.get("picks") if isinstance(data, dict) else None
        if not picks:
            return []

        score_map = {"高相关": 2.6, "中相关": 1.6, "弱相关": 0.8}
        ranked = []
        used = set()
        for pick in picks:
            if not isinstance(pick, dict):
                continue
            idx = pick.get("index")
            if not isinstance(idx, int) or idx < 0 or idx >= len(pool) or idx in used:
                continue
            used.add(idx)
            item = pool[idx]
            fit_level = pick.get("fitLevel") if pick.get("fitLevel") in score_map else "中相关"
            reason = self.clean_text(pick.get("reason") or "") or f"{fit_level}：账号读者会关注的话题"
            usage = self.clean_text(pick.get("usageSuggestion") or "") or self._trend_usage_suggestion(
                item.get("title", ""), target_domain, fit_level, []
            )
            ranked.append({
                "title": item.get("title", ""),
                "platformId": item.get("platformId", ""),
                "platformName": item.get("platformName", "") or item.get("platformId", ""),
                "rank": int(item.get("rank") or 999),
                "url": item.get("url", ""),
                "score": score_map[fit_level],
                "fitLevel": fit_level,
                "matchedKeywords": [],
                "reason": reason,
                "usageSuggestion": usage,
            })
        return ranked

    def _build_relevance_keywords(self, target_domain="", viral_text="", user_history=""):
        keywords = {}

        def add(word, weight):
            word = self.clean_text(word).strip().lower()
            if len(word) < 2 or len(word) > 16:
                return
            keywords[word] = max(keywords.get(word, 0), weight)

        base_text = f"{target_domain}\n{viral_text[:400]}\n{user_history[:400]}"
        for part in re.split(r"[/,，、\s|｜]+", target_domain or ""):
            add(part, 2.2)

        domain_map = {
            "旅游": ["旅游", "旅行", "攻略", "景区", "酒店", "民宿", "机票", "高铁", "城市", "路线", "周末", "亲子", "避坑", "打卡", "出行", "门票", "美食", "本地", "生活", "露营", "自驾", "citywalk"],
            "本地生活": ["本地", "城市", "周末", "吃喝玩乐", "探店", "路线", "攻略", "避坑", "美食", "商圈", "展览", "打卡"],
            "半导体": ["半导体", "芯片", "微电子", "IC", "校招", "秋招", "实习", "项目", "薪资", "大模型", "AI", "PCB", "英伟达", "台积电", "华为"],
            "职场": ["职场", "求职", "校招", "秋招", "实习", "简历", "面试", "薪资", "跳槽", "转行", "offer", "HR"],
            "美妆": ["美妆", "护肤", "化妆", "口红", "粉底", "防晒", "变美", "种草", "测评"],
            "美食": ["美食", "食谱", "减脂", "低卡", "鸡胸肉", "早餐", "晚餐", "空气炸锅", "食材"],
            "AI": ["AI", "大模型", "DeepSeek", "OpenAI", "算力", "智能体", "应用", "提示词", "模型"],
            "财经": ["A股", "基金", "股票", "投资", "黄金", "利率", "IPO", "消费", "避雷", "行情"],
        }
        for domain_key, words in domain_map.items():
            if domain_key.lower() in base_text.lower():
                for word in words:
                    add(word, 1.25)

        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}", base_text):
            if token in ("这个", "真的", "一个", "可以", "没有", "什么", "如何", "就是", "自己"):
                continue
            add(token, 0.45)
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
            lines.append(
                f"- [{item['fitLevel']} score={item['score']} {item['platformName']}#{item['rank']}] "
                f"{item['title']}｜命中: {', '.join(item['matchedKeywords']) or '无'}｜建议: {item['usageSuggestion']}"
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

    def _load_comment_samples(self, comment_files, limit=10):
        samples = []
        seen = set()
        for file_path in comment_files:
            for item in self._load_notes(file_path):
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

    def _articles_from_samples(self, user_history):
        text = self.clean_text(user_history)
        if not text:
            return []
        chunks = re.split(r"【账号样本\d+】", text)
        articles = []
        for idx, chunk in enumerate([x.strip() for x in chunks if x.strip()]):
            title_match = re.search(r"标题[:：]\s*(.+)", chunk)
            body_match = re.search(r"正文[:：]\s*([\s\S]+)", chunk)
            title = self.clean_text(title_match.group(1)) if title_match else f"账号样本 {idx + 1}"
            content = self.clean_text(body_match.group(1)) if body_match else chunk
            if not content:
                continue
            articles.append({
                "title": title[:80],
                "content": content,
                "format": "图文",
                "publish_time": "小红书主页抓取",
                "likes": "未抓取",
            })
        return articles

    def _profile_for_workflow(self, persona, articles=None):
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
            "articles": articles or [],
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
            # 爆款本身的话题（用作后续创作的默认话题）
            "topic": self.clean_text(skeleton.get("one_sentence_summary") or ""),
            "rawSkillA": skeleton,
        }

    def run_account_profile(self, payload):
        creator_history = self.fetch_creator_style_samples(
            creator_url=payload.get("creatorUrl") or "",
            max_notes=payload.get("creatorSampleCount") or 3,
            manual_history=payload.get("manualHistory") or "",
        )
        inputs = self.normalize_inputs(
            "",
            payload.get("targetDomain") or "旅游攻略/本地生活",
            creator_history,
            payload.get("desiredTone") or "",
            "",
            "",
        )
        if not inputs["user_history_clean"]:
            raise ValueError("第一步需要账号主页链接或手动账号样本，才能提取真实账号风格。")
        persona = self.extract_user_persona(
            inputs["target_domain"],
            inputs["user_history_clean"],
            inputs["desired_tone"],
        )
        articles = self._articles_from_samples(inputs["user_history_clean"])
        return {
            "status": "success",
            "mode": "account_profile",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "persona": persona,
            "profileForWorkflow": self._profile_for_workflow(persona, articles),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }

    def run_account_trends(self, payload):
        """第二步：用 TrendRadar 找与账号相关的热点话题（trendradar 优先，前端再做 LLM 兜底）。"""
        trend_bundle = self.fetch_relevant_trends(
            target_domain=payload.get("targetDomain") or "",
            viral_text="",
            user_history=payload.get("userHistory") or "",
            manual_trends=payload.get("manualTrends") or "",
            run_trendradar=bool(payload.get("runTrendradar", True)),
            exclude_titles=payload.get("excludeTitles") or [],
            page_size=int(payload.get("pageSize") or 8),
        )
        return {
            "status": "success",
            "mode": "account_trends",
            "pipelineVersion": PIPELINE_VERSION,
            "trendInsights": trend_bundle,
            "logs": self.logs,
            "sourceMeta": {
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }

    def run_viral_skeleton(self, payload):
        viral_text = self.fetch_viral_source(
            post_url=payload.get("viralUrl") or "",
            manual_viral_text=payload.get("manualViralText") or "",
            fetch_comments=bool(payload.get("fetchComments")),
            comment_limit=int(payload.get("commentLimit") or 10),
        )
        # 爆款骨架分析阶段不再筛选热点（热点选择已统一收敛到第二步的“热门话题”页）
        inputs = self.normalize_inputs(
            viral_text,
            payload.get("targetDomain") or "旅游攻略/本地生活",
            payload.get("userHistory") or "",
            payload.get("desiredTone") or "",
            "",
            self.viral_comments_text,
        )
        skeleton = self.extract_viral_skeleton(inputs["viral_text_clean"])
        return {
            "status": "success",
            "mode": "viral_skeleton",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "viralSkeleton": skeleton,
            "trendInsights": {"items": [], "recommended_items": [], "trend_text": ""},
            "skeletonForWorkflow": self._skeleton_for_workflow(skeleton),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }

    def run(self, payload):
        mode = payload.get("mode") or "full"
        if mode == "account_profile":
            return self.run_account_profile(payload)
        if mode == "account_trends":
            return self.run_account_trends(payload)
        if mode == "viral_skeleton":
            return self.run_viral_skeleton(payload)

        viral_text = self.fetch_viral_source(
            post_url=payload.get("viralUrl") or "",
            manual_viral_text=payload.get("manualViralText") or "",
            fetch_comments=bool(payload.get("fetchComments")),
            comment_limit=int(payload.get("commentLimit") or 10),
        )
        creator_history = self.fetch_creator_style_samples(
            creator_url=payload.get("creatorUrl") or "",
            max_notes=payload.get("creatorSampleCount") or 3,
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
        articles = self._articles_from_samples(inputs["user_history_clean"])
        return {
            "status": "success",
            "pipelineVersion": PIPELINE_VERSION,
            "cleanInputs": inputs,
            "persona": persona,
            "viralSkeleton": skeleton,
            "topicOptions": topics_data.get("topic_options", []),
            "trendInsights": trend_bundle,
            "profileForWorkflow": self._profile_for_workflow(persona, articles),
            "skeletonForWorkflow": self._skeleton_for_workflow(skeleton),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
                "sourceInfo": self.source_info,
            },
        }



