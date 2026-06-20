import glob
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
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
    return candidates[1]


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
        result = subprocess.run(
            ["uv", "run", "main.py", "--platform", "xhs", "--lt", "qrcode", "--type", "detail"],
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
            if manual_viral_text:
                self.log("未提供小红书仿写帖子链接，使用手动帖子文本做结构分析。")
            else:
                self.log("未提供小红书仿写帖子链接/文本，使用兜底样例维持后续结构分析流程。")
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
            self.log(f"MediaCrawler 爆款抓取失败，使用兜底文本: {e}")
            self.source_info["viral"] = {
                "mode": "fallback",
                "url": post_url,
                "contentLength": len(manual_viral_text or CRAWLER_FALLBACK_TEXT),
                "error": str(e),
                "commentEnabled": bool(fetch_comments),
                "commentCount": 0,
            }
            return manual_viral_text or CRAWLER_FALLBACK_TEXT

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

        self.log(f"正在从账号主页提取风格样本，优先选择可见互动热度最高的 {max_notes} 篇。")
        try:
            note_candidates = self._extract_profile_note_candidates(creator_url, max_notes)
            note_links = [item.get("url") for item in note_candidates if item.get("url")]
            if not note_links:
                raise RuntimeError("主页可访问，但没有提取到可用帖子链接。")
            hot_summary = "；".join(
                [
                    f"{idx + 1}.热度{int(item.get('score') or 0)}"
                    for idx, item in enumerate(note_candidates[:max_notes])
                ]
            )
            self.log(f"主页热门帖子链接提取成功: {len(note_links)} 条。{hot_summary}")
            files, _comment_files = self._run_mediacrawler_detail(note_links, timeout=260, fetch_comments=False)
            samples = []
            seen = set()
            for file in files:
                for note in self._load_notes(file):
                    text = self._note_to_text(note, prefix_title="标题：", prefix_body="正文：")
                    key = note.get("note_id") or note.get("id") or text[:80]
                    if not text or key in seen:
                        continue
                    seen.add(key)
                    samples.append(f"【账号样本{len(samples) + 1}】\n{text}")
                    if len(samples) >= max_notes:
                        break
                if len(samples) >= max_notes:
                    break
            if not samples:
                raise ValueError("账号样本文件存在，但没有可用标题/正文。")
            self.log(f"账号样本读取成功: {len(samples)} 篇。")
            self.source_info["creator"] = {
                "mode": "mediacrawler_profile",
                "url": creator_url,
                "sampleCount": len(samples),
                "noteLinks": note_links,
                "selectionStrategy": "top_visible_engagement",
                "noteCandidates": note_candidates[:max_notes],
                "contentLength": sum(len(s) for s in samples),
            }
            return "\n\n".join(samples)
        except Exception as e:
            self.log(f"账号样本抓取失败，使用手动账号历史: {e}")
            self.source_info["creator"] = {
                "mode": "fallback",
                "url": creator_url,
                "sampleCount": 1 if manual_history else 0,
                "contentLength": len(manual_history),
                "error": str(e),
            }
            return manual_history

    def _extract_profile_note_links(self, creator_url, max_notes):
        return [item.get("url") for item in self._extract_profile_note_candidates(creator_url, max_notes) if item.get("url")]

    def _extract_profile_note_candidates(self, creator_url, max_notes):
        script = f"""
import asyncio, json
import re
from pathlib import Path
from playwright.async_api import async_playwright
creator_url = {json.dumps(creator_url, ensure_ascii=False)}
max_notes = {int(max_notes)}
user_data_dir = Path("browser_data/xhs_user_data_dir").resolve()
def parse_count(text):
    text = str(text or '').replace(',', '').strip()
    if not text:
        return 0
    match = re.search(r'(\\d+(?:\\.\\d+)?)\\s*([万wW千kK]?)', text)
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2).lower()
    if unit in ('万', 'w'):
        value *= 10000
    elif unit in ('千', 'k'):
        value *= 1000
    return int(value)
async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={{"width": 1600, "height": 1000}},
        )
        page = await ctx.new_page()
        await page.goto(creator_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(5000)
        for _ in range(3):
            await page.mouse.wheel(0, 900)
            await page.wait_for_timeout(1200)
        raw_items = await page.evaluate('''() => {{
            const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a.cover[href]'));
            const rows = [];
            for (const a of anchors) {{
                const href = a.href || '';
                if (!href.includes('/explore/')) continue;
                const card = a.closest('section, div.note-item, div.feeds-page, div[class*="note"], div[class*="cover"], div') || a;
                const text = (card && card.innerText ? card.innerText : a.innerText || '').trim();
                const titleNode = card ? card.querySelector('[class*="title"], .title, span, p') : null;
                rows.push({{
                    url: href,
                    title: titleNode ? (titleNode.innerText || '').trim() : '',
                    text
                }});
            }}
            const seen = new Set();
            return rows.filter(item => {{
                if (!item.url || seen.has(item.url)) return false;
                seen.add(item.url);
                return true;
            }}).slice(0, Math.max(20, max_notes * 6));
        }}''')
        await ctx.close()
        candidates = []
        for idx, item in enumerate(raw_items):
            text = item.get("text") or ""
            nums = [parse_count(x) for x in re.findall(r'\\d+(?:\\.\\d+)?\\s*[万wW千kK]?', text)]
            score = max(nums) if nums else 0
            candidates.append({{
                "url": item.get("url") or "",
                "title": item.get("title") or "",
                "score": score,
                "visibleText": text[:120],
                "originalIndex": idx
            }})
        candidates.sort(key=lambda x: (x["score"], -x["originalIndex"]), reverse=True)
        selected = candidates[:max_notes]
        print("__XHS_PROFILE_LINKS__" + json.dumps(selected, ensure_ascii=False))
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
            timeout=100,
        )
        marker = "__XHS_PROFILE_LINKS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从主页提取到帖子链接。错误片段: {result.stderr[-260:]}")
        raw_items = json.loads(marker_line[len(marker):])
        candidates = []
        seen = set()
        for idx, item in enumerate(raw_items):
            if isinstance(item, str):
                item = {"url": item, "score": 0, "originalIndex": idx}
            url = str(item.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            candidates.append({
                "url": url,
                "title": item.get("title") or "",
                "score": int(item.get("score") or 0),
                "visibleText": item.get("visibleText") or "",
                "originalIndex": int(item.get("originalIndex") or idx),
            })
        return candidates[:max_notes]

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
        relevant = ranked[:8]
        recommended = [item for item in relevant if item["score"] >= 1.4][:5]

        trend_text = self._format_trends_for_prompt(recommended)
        self.source_info["trends"] = {
            "mode": "trendradar_relevance_rank",
            "dbFile": latest_db,
            "candidateCount": len(candidates),
            "displayCount": len(relevant),
            "recommendedCount": len(recommended),
        }
        self.log(
            f"TrendRadar 相关热点筛选完成: 候选 {len(candidates)} 条，展示 {len(relevant)} 条，"
            f"高/中相关 {len([x for x in relevant if x['score'] >= 1.4])} 条。"
        )
        return {
            "trend_text": trend_text,
            "items": relevant,
            "recommended_items": recommended,
            "db_file": latest_db,
            "candidate_count": len(candidates),
        }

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
