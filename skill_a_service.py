import glob
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MEDIACRAWLER_DIR = os.getenv(
    "MEDIACRAWLER_DIR",
    os.path.join(BASE_DIR, "third_party", "MediaCrawler"),
)
TRENDRADAR_DIR = os.getenv(
    "TRENDRADAR_DIR",
    os.path.join(BASE_DIR, "third_party", "TrendRadar"),
)
PIPELINE_VERSION = "2026-06-06-main-project-skill-a"

CRAWLER_FALLBACK_TEXT = """
别再盲目收藏攻略了！真正影响体验的不是你看了多少篇推荐，而是有没有先搞清楚顺序和避坑点。
很多人一边担心踩雷，一边只保存清单，却没有判断哪些地方适合自己、哪些安排会浪费时间。
真正有用的攻略，应该讲清楚：先做什么、为什么这样排、哪里容易踩坑、最后怎么按自己的情况调整。
""".strip()


class SkillAService:
    def __init__(self, config=None):
        self.config = config or {}
        self.logs = []

    def log(self, message):
        self.logs.append(str(message))

    def clean_text(self, raw_text):
        if not raw_text:
            return ""
        text = str(raw_text)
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
        provider = self.config.get("provider")
        model = (self.config.get("modelName") or "").strip()
        key = (self.config.get("apiKey") or "").strip()
        base_url = (self.config.get("baseUrl") or "").strip()

        if provider == "mock":
            return self._mock_json(prompt)
        if not key:
            raise ValueError("当前模型配置缺少 API Key，无法运行 Skill A。")

        if not model:
            if provider == "deepseek":
                model = "deepseek-chat"
            elif provider == "openai":
                model = "gpt-4o-mini"
            elif provider == "gemini":
                model = "gemini-2.5-flash"
            elif provider == "anthropic":
                model = "claude-3-5-sonnet-latest"

        system_prompt = system_prompt or (
            "你是一个严谨的 JSON 输出机器。只输出合法 JSON，不要输出 Markdown，"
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
                endpoint = "https://api.openai.com/v1/chat/completions"
                if provider == "deepseek":
                    endpoint = "https://api.deepseek.com/chat/completions"
                if base_url:
                    clean_url = base_url.rstrip("/")
                    endpoint = (
                        clean_url
                        if clean_url.endswith("/chat/completions")
                        else f"{clean_url}/v1/chat/completions" if provider == "openai" else f"{clean_url}/chat/completions"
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

    def _guess_target_domain(self, prompt):
        match = re.search(r"【目标赛道】\s*(.*?)\s*(?:【|$)", prompt or "", flags=re.DOTALL)
        if match:
            return self.clean_text(match.group(1)) or "目标赛道"
        match = re.search(r'"domain"\s*:\s*"([^"]+)"', prompt or "")
        if match:
            return self.clean_text(match.group(1)) or "目标赛道"
        match = re.search(r'"positioning"\s*:\s*"围绕([^"]+?)提供', prompt or "")
        if match:
            return self.clean_text(match.group(1)) or "目标赛道"
        return "目标赛道"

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
                "body_logic": ["先点出问题", "解释原因", "给出具体建议", "提醒避坑"],
                "evidence_style": "用真实体验、路线/清单/步骤、对比和细节支撑观点",
                "emotion_curve": "共情焦虑 -> 具体拆解 -> 给出路径 -> 鼓励行动",
                "cta_style": "引导收藏、评论补充需求或按清单行动",
            },
            "writing_rules": ["不要空泛口号", "每段尽量有具体信息", "热点不合适就不硬蹭"],
            "content_boundaries": ["不编造事实", "不做无依据承诺", "不制造夸张焦虑"],
        }

    def _mock_json(self, prompt):
        target_domain = self._guess_target_domain(prompt)
        if "账号风格指纹分析师" in prompt:
            return self._fallback_persona(target_domain)
        if "爆款解剖师" in prompt:
            return {
                "one_sentence_summary": "原文用强结果承诺包装一个低门槛行动方案。",
                "hook": "用“相信我/别再”等强提醒加结果承诺抓住注意力。",
                "core_conflict": "用户想改变现状，但缺少简单可执行路径。",
                "emotional_arc": ["被点醒", "看到简单方案", "产生可复制感", "想收藏行动"],
                "body_structure": ["痛点开场", "抛出解决方案", "拆材料/步骤", "强化效果"],
                "viral_devices": ["强承诺", "低门槛", "步骤感", "收藏驱动"],
                "reusable_formula": "别再{错误做法}，用{低门槛方案}，完成{具体步骤}，得到{可感知结果}。",
                "call_to_action": "通过清单感和结果感促使收藏。",
                "imitation_constraints": ["保留结果承诺和步骤感", "不要照搬原行业表达"],
            }
        return {
            "topic_options": [
                {
                    "title_idea": f"别再盲目收藏攻略了，{target_domain}先看这条避坑路线",
                    "target_reader": f"正在了解{target_domain}、但不知道从哪里下手的人",
                    "migration_logic": "保留原爆款的低门槛步骤感，替换成目标赛道里的真实决策路径。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "从常见误区切入，给出清单、顺序、预算/时间/行动建议。",
                    "risk_note": "不要编造未经验证的信息，避免过度承诺。",
                },
                {
                    "title_idea": f"{target_domain}真正容易踩坑的不是贵，而是顺序错了",
                    "target_reader": f"准备投入时间或金钱体验{target_domain}的人",
                    "migration_logic": "保留原爆款的反差提醒和步骤拆解感，把“材料步骤”换成“决策步骤”。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "拆成先判断适不适合、再选路线、再避坑、最后行动四段。",
                    "risk_note": "不要把个人体验包装成绝对标准。",
                },
                {
                    "title_idea": f"第一次做{target_domain}，照这个清单准备会稳很多",
                    "target_reader": f"第一次尝试{target_domain}、希望少踩坑的新手",
                    "migration_logic": "沿用原文的低门槛行动承诺，转成目标赛道的新手准备清单。",
                    "used_trend": "未使用，不硬蹭",
                    "content_angle": "用准备前、进行中、结束后三个阶段给具体建议。",
                    "risk_note": "避免制造万能模板感，保留因人而异的提醒。",
                }
            ]
        }

    def fetch_viral_source(self, post_url=None, manual_viral_text=""):
        manual_viral_text = self.clean_text(manual_viral_text)
        if not post_url:
            self.log("未提供爆款链接，使用手动爆款文本。")
            return manual_viral_text or CRAWLER_FALLBACK_TEXT

        self.log(f"正在由 MediaCrawler 拉取爆款: {post_url}")
        try:
            config_path = os.path.join(MEDIACRAWLER_DIR, "config", "xhs_config.py")
            with open(config_path, "r", encoding="utf-8") as f:
                config_text = f.read()
            new_line = f'XHS_SPECIFIED_NOTE_URL_LIST = ["{post_url}"]'
            if re.search(r"XHS_SPECIFIED_NOTE_URL_LIST\s*=\s*\[.*?\]", config_text, flags=re.DOTALL):
                config_text = re.sub(
                    r"XHS_SPECIFIED_NOTE_URL_LIST\s*=\s*\[.*?\]",
                    new_line,
                    config_text,
                    flags=re.DOTALL,
                )
            else:
                config_text += "\n" + new_line + "\n"
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(config_text)

            json_dir = os.path.join(MEDIACRAWLER_DIR, "data", "xhs", "json")
            before_files = set(glob.glob(os.path.join(json_dir, "*_contents_*.json")))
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
                timeout=180,
            )
            if result.returncode != 0:
                self.log(f"MediaCrawler 返回非 0，尝试读取本次新结果: {result.stderr[-240:]}")

            files = self._new_content_files(json_dir, before_files, start_ts)
            if not files:
                raise FileNotFoundError("本次 MediaCrawler 没有生成新的 contents JSON。")
            note = self._load_notes(files[-1])[0]
            text = self._note_to_text(note, prefix_title="【源爆款标题】", prefix_body="【源爆款正文】")
            if not text:
                raise ValueError("MediaCrawler 输出存在，但标题/正文为空。")
            self.log("MediaCrawler 爆款原文读取成功。")
            return text
        except Exception as e:
            self.log(f"MediaCrawler 爆款抓取失败，使用兜底文本: {e}")
            return manual_viral_text or CRAWLER_FALLBACK_TEXT

    def fetch_creator_style_samples(self, creator_url="", max_notes=3, manual_history=""):
        manual_history = self.clean_text(manual_history)
        creator_url = str(creator_url or "").strip()
        max_notes = max(1, min(int(max_notes or 3), 5))
        if not creator_url:
            self.log("未提供账号主页链接，使用手动账号历史。")
            return manual_history

        self.log(f"正在从账号主页少量提取风格样本，最多 {max_notes} 篇。")
        json_dir = os.path.join(MEDIACRAWLER_DIR, "data", "xhs", "json")
        try:
            note_links = self._extract_profile_note_links(creator_url, max_notes)
            if not note_links:
                raise RuntimeError("主页可访问，但没有提取到可用帖子链接。")
            self.log(f"主页帖子链接提取成功: {len(note_links)} 条。")

            before_files = set(glob.glob(os.path.join(json_dir, "*_contents_*.json")))
            start_ts = time.time()
            env = os.environ.copy()
            env["MPLBACKEND"] = "Agg"
            env["PYTHONIOENCODING"] = "utf-8"
            result = subprocess.run(
                [
                    "uv", "run", "main.py",
                    "--platform", "xhs",
                    "--lt", "qrcode",
                    "--type", "detail",
                    "--specified_id", ",".join(note_links),
                    "--get_comment", "false",
                    "--max_concurrency_num", "1",
                ],
                cwd=MEDIACRAWLER_DIR,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                env=env,
                timeout=240,
            )
            if result.returncode != 0:
                self.log(f"账号样本详情抓取返回非 0，尝试读取新结果: {result.stderr[-240:]}")

            files = self._new_content_files(json_dir, before_files, start_ts)
            if not files:
                raise FileNotFoundError("本次账号样本详情抓取没有生成新的 contents JSON。")

            samples = []
            seen = set()
            for file in files:
                for note in self._load_notes(file):
                    note_id = note.get("note_id") or note.get("id") or ""
                    text = self._note_to_text(note, prefix_title="标题：", prefix_body="正文：")
                    key = note_id or text[:80]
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
            return "\n\n".join(samples)
        except Exception as e:
            self.log(f"账号样本抓取失败，使用手动账号历史: {e}")
            return manual_history

    def _extract_profile_note_links(self, creator_url, max_notes):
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
        links = await page.evaluate("(maxNotes) => Array.from(document.querySelectorAll('a.cover[href*=\\\\\\"xsec_token\\\\\\"]')).map(a => a.href).filter(Boolean).slice(0, maxNotes)", max_notes)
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
            timeout=90,
        )
        marker = "__XHS_PROFILE_LINKS__"
        marker_line = next((line for line in result.stdout.splitlines() if line.startswith(marker)), "")
        if not marker_line:
            raise RuntimeError(f"未从主页提取到帖子链接。错误片段: {result.stderr[-240:]}")
        return json.loads(marker_line[len(marker):])[:max_notes]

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
                self.log(f"TrendRadar 更新可能失败，将读取已有数据库: {result.stderr[-240:]}")
        except Exception as e:
            self.log(f"无法启动 TrendRadar，将读取已有数据库: {e}")

    def fetch_trends(self, manual_trends="", run_trendradar=False):
        manual_trends = self.clean_text(manual_trends)
        if run_trendradar:
            self.update_latest_trends()
        try:
            candidates = []
            candidates.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "news", "*.db")))
            candidates.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "sqlite", "*.db")))
            db_files = sorted(set(candidates), key=os.path.getmtime)
            if not db_files:
                return manual_trends or "今日暂无可用热点数据库。"
            latest_db = db_files[-1]
            conn = sqlite3.connect(latest_db)
            cursor = conn.cursor()
            table_names = [
                row[0]
                for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            ]
            trends = []
            if "news_items" in table_names:
                cursor.execute("SELECT title FROM news_items LIMIT 10")
                trends = [row[0] for row in cursor.fetchall()]
            elif "news" in table_names:
                cursor.execute("SELECT title FROM news LIMIT 10")
                trends = [row[0] for row in cursor.fetchall()]
            conn.close()
            self.log(f"TrendRadar 热点读取成功: {os.path.basename(latest_db)}")
            return "\n".join([f"- {title}" for title in trends]) if trends else manual_trends
        except Exception as e:
            self.log(f"TrendRadar 读取失败: {e}")
            return manual_trends or f"暂未读取到热点数据: {e}"

    def _new_content_files(self, json_dir, before_files, start_ts):
        all_files = sorted(glob.glob(os.path.join(json_dir, "*_contents_*.json")), key=os.path.getmtime)
        return [f for f in all_files if f not in before_files or os.path.getmtime(f) >= start_ts - 1]

    def _load_notes(self, file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else [data]

    def _note_to_text(self, note, prefix_title="", prefix_body=""):
        title = note.get("title", "") or note.get("note_title", "") or note.get("作品标题", "")
        desc = note.get("desc", "") or note.get("content", "") or note.get("作品描述", "")
        return self.clean_text(f"{prefix_title}{title}\n{prefix_body}{desc}")

    def normalize_inputs(self, viral_text, target_domain, user_history="", desired_tone="", trends=""):
        return {
            "viral_text_clean": self.clean_text(viral_text),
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
注意：不要复述样本内容，不要评价账号好坏，只提炼结构、语气和写作习惯。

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
  "tone": "说话语气，要具体，不要只写真诚/专业",
  "structure_fingerprint": {{
    "title_patterns": ["常用标题结构1", "常用标题结构2"],
    "opening_hooks": ["开头如何抓人1", "开头如何抓人2"],
    "paragraph_rhythm": "段落长短、换行、感叹号/反问/数字清单的使用习惯",
    "body_logic": ["正文推进步骤1", "正文推进步骤2", "正文推进步骤3"],
    "evidence_style": "通常用什么证明观点：经历、数据、案例、清单、对比等",
    "emotion_curve": "读者情绪如何被推动：焦虑-安慰-行动，或否定-解释-建议等",
    "cta_style": "结尾通常如何引导收藏、评论、私信或行动"
  }},
  "writing_rules": ["后续仿写必须遵守的规则1", "规则2", "规则3"],
  "content_boundaries": ["这个账号不应该写什么", "表达上要避开什么"]
}}
"""
        return self._call_llm_json(prompt)

    def extract_viral_skeleton(self, viral_text):
        prompt = f"""
你是“爆款解剖师”。请对下面这篇爆款文案做“剥肉留骨”：
不要复述它讲了什么具体行业内容，而要提炼它为什么容易传播。

【爆款原文】
{viral_text}

请输出 JSON，字段必须包含：
{{
  "one_sentence_summary": "这篇原文表面上在讲什么",
  "hook": "开头钩子：它如何在前3秒抓住读者",
  "core_conflict": "核心冲突/焦虑/欲望是什么",
  "emotional_arc": ["情绪步骤1", "情绪步骤2", "情绪步骤3", "情绪步骤4"],
  "body_structure": ["正文结构步骤1", "正文结构步骤2", "正文结构步骤3"],
  "viral_devices": ["使用了哪些爆款技巧，如反差、制造紧迫感、数字清单、身份代入等"],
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

请先不要写全文，只策划 3 个方向。每个方向都必须做到：
1. 保留原爆款的底层结构和情绪节奏。
2. 换成目标赛道里的真实问题、真实场景、真实痛点。
3. 如果热点适合，就自然结合；如果热点不适合，明确说明不硬蹭。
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
        emotion_parts = []
        if skeleton.get("core_conflict"):
            emotion_parts.append(skeleton["core_conflict"])
        arc = skeleton.get("emotional_arc") or []
        emotion_parts.extend(arc if isinstance(arc, list) else [str(arc)])
        devices = skeleton.get("viral_devices") or []
        if not isinstance(devices, list):
            devices = [str(devices)]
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
        )
        creator_history = self.fetch_creator_style_samples(
            creator_url=payload.get("creatorUrl") or "",
            max_notes=payload.get("creatorSampleCount") or 3,
            manual_history=payload.get("manualHistory") or "",
        )
        trends = self.fetch_trends(
            manual_trends=payload.get("manualTrends") or "",
            run_trendradar=bool(payload.get("runTrendradar")),
        )
        inputs = self.normalize_inputs(
            viral_text,
            payload.get("targetDomain") or "微电子/半导体职业发展",
            creator_history,
            payload.get("desiredTone") or "",
            trends,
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
            "profileForWorkflow": self._profile_for_workflow(persona),
            "skeletonForWorkflow": self._skeleton_for_workflow(skeleton),
            "logs": self.logs,
            "sourceMeta": {
                "mediaCrawlerDir": MEDIACRAWLER_DIR,
                "trendRadarDir": TRENDRADAR_DIR,
            },
        }
