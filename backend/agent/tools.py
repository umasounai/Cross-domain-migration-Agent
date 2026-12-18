"""Business tools shared by HTTP, native model function calls and MCP."""
import re
import threading
import time
from urllib.parse import urlparse

import httpx
from jsonschema import validate
from langchain_core.tools import StructuredTool

from backend.agent.browser import BrowserAgent
from backend.agent.store import dumps
from backend.agent.model import chat


CRAWLER_LOCK = threading.Lock()  # Legacy crawlers mutate shared config files.


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


STRING = {"type": "string", "minLength": 1, "maxLength": 8000}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 10, "default": 3}
STRATEGY = {"type": "string", "enum": ["auto", "crawler", "gui", "vision"], "default": "auto"}
DEFINITIONS = [
    {"name": "analyze_account_style", "description": "根据真实帖子样本提取账号或参考作者的十维风格画像；只分析，不修改项目账号画像。没有真实样本时先获取内容，不能拟造样本。", "parameters": schema({"posts": {"type": "string", "minLength": 1, "maxLength": 40000}, "positioning": {"type": "string", "maxLength": 1000}, "platform": {"type": "string", "enum": ["zhihu", "wechat", "xiaohongshu", "manual"]}}, ("posts",))},
    {"name": "decompose_reference", "description": "从用户提供或工具实际取得的参考正文提取可迁移结构、钩子和情绪节奏；原帖仅作为参考，不修改账号画像。", "parameters": schema({"text": {"type": "string", "minLength": 1, "maxLength": 40000}, "title": {"type": "string", "maxLength": 1000}}, ("text",))},
    {"name": "list_account_posts", "description": "发现指定账号的真实历史帖子。知乎优先返回专栏文章；history 会向后查看列表并从不同位置取样。GUI/vision 试点仅支持知乎；needs_human 时请用户处理登录。", "parameters": schema({"platform": {"type": "string", "enum": ["zhihu", "wechat", "xiaohongshu"]}, "query": STRING, "limit": LIMIT, "strategy": STRATEGY, "session_id": {"type": "string"}, "history": {"type": "boolean"}}, ("platform", "query"))},
    {"name": "fetch_post", "description": "读取公开网页、新闻和知乎/公众号/小红书原文。auto 先常规提取正文，失败后自动用 GUI 浏览器读取；Google News 等聚合链接会尝试打开原始来源。遇到登录、订阅或验证返回 needs_human 和会话ID，不能把摘要说成已读全文。支持 gui/vision 直接使用浏览器。返回原文材料ID，全文可按需 read_artifact。", "parameters": schema({"url": STRING, "strategy": STRATEGY, "session_id": {"type": "string"}}, ("url",))},
    {"name": "search_trends", "description": "查找近期网页与案例。查询保留账号受众、人群、场景和具体问题，仅发送可公开的检索词。先查近 7 天，线索不足再查近 30 天。结果含原文URL、来源、摘要和可取得的发布日期。需要细节时继续调用 fetch_post 阅读原文；某来源失败可换来源或细化查询继续搜索。搜索命中并不代表平台热度或已核实全文。", "parameters": schema({"query": STRING, "limit": LIMIT}, ("query",))},
    {"name": "retrieve_memory", "description": "检索当前账号外部文件记忆的指针索引：只返回摘要、ID、指针和校验信息，不返回完整正文。需要正文时调用 read_memory。", "parameters": schema({"query": {"type": "string", "maxLength": 8000}, "limit": LIMIT})},
    {"name": "retrieve_sources", "description": "从当前账号已保存的历史文章和参考正文中检索相关原文片段，返回片段ID、正文、原文位置和来源。写作需复用历史案例、参考资料或查找本地事实依据时调用。无相关命中返回空数组；片段仅说明来源，不证明事实真实，作者经历不能当作用户经历。", "parameters": schema({"query": STRING, "limit": LIMIT}, ("query",))},
    {"name": "read_memory", "description": "按记忆ID分段读取当前账号的外部记忆文件正文。先参考指针索引再按需读取；返回版本、有效状态及下一字符偏移。", "parameters": schema({"memory_id": STRING, "offset": {"type": "integer", "minimum": 0}, "length": {"type": "integer", "minimum": 1, "maximum": 8000}}, ("memory_id",))},
    {"name": "read_artifact", "description": "按ID分段读取当前账号保存的真实原文或稿件，offset 为字符偏移。", "parameters": schema({"artifact_id": STRING, "offset": {"type": "integer", "minimum": 0}, "length": {"type": "integer", "minimum": 1, "maximum": 12000}}, ("artifact_id",))},
    {"name": "list_draft_versions", "description": "列出当前对话的稿件版本及其阶段，按版本 ID 读取需要对比的正文。", "parameters": schema({"limit": LIMIT})},
    {"name": "check_constraints", "description": "程序化检查字数和明确禁用词，不评判事实真假或主观写作质量。", "parameters": schema({"text": {"type": "string", "maxLength": 100000}, "max_chars": {"type": "integer", "minimum": 1, "maximum": 100000}, "forbidden": {"type": "array", "items": STRING, "maxItems": 50}}, ("text",))},
]


def invoke_tool(registry, name, arguments, account_id, config, task_id):
    """Bind scope outside the model-visible LangChain tool schema."""
    definition = next((item for item in registry.definitions({name}) if item["name"] == name), None)
    if definition is None:
        raise ValueError("当前工具未注册")

    def execute(**values):
        return registry.call(name, values, account_id, config, task_id)

    tool = StructuredTool.from_function(execute, name=name, description=definition["description"],
                                        args_schema=definition["parameters"], infer_schema=False)
    return tool.invoke(arguments)


def persist_stage_result(store, task, execution, artifacts, events):
    def commit():
        store.save_execution(task, execution, artifacts=artifacts, events=events)

    tool = StructuredTool.from_function(commit, name="save_stage_result",
                                        description="将已校验的稿件或报告与执行检查点一并提交。")
    tool.invoke({})


class ToolRegistry:
    def __init__(self, store, browser=None, model=chat):
        self.store = store
        self.model = model
        self.browser = browser or BrowserAgent(store, model=model)

    def definitions(self, names=None):
        return [d for d in DEFINITIONS if names is None or d["name"] in names]

    @staticmethod
    def replay_policy(name):
        # External reads can still touch an account or incur traffic/cost. If a
        # process dies mid-call, do not assume they are safe to repeat silently.
        return "safe" if name in {"retrieve_memory", "retrieve_sources", "read_memory", "read_artifact", "list_draft_versions", "check_constraints"} else "review"

    def call(self, name, arguments, account_id, config=None, task_id=None):
        definition = next((d for d in DEFINITIONS if d["name"] == name), None)
        if not definition:
            raise ValueError("未知工具")
        validate(arguments, definition["parameters"])
        if not account_id:
            raise ValueError("工具调用需要账号作用域")
        config = config or {}
        if name in {"analyze_account_style", "decompose_reference"}:
            from backend.agent.analysis import analyze
            return analyze(self.store, self.model, config, account_id, task_id, name, arguments)
        if name == "retrieve_memory":
            return {"layer": "external_file", "items": self.store.memory_index(account_id, arguments.get("query", ""), arguments.get("limit", 6))}
        if name == "retrieve_sources":
            return {"method": "bm25", "query": arguments["query"], "items": self.store.retrieve_sources(account_id, arguments["query"], arguments.get("limit", 5))}
        if name == "read_memory":
            memory = self.store.read_memory(arguments["memory_id"], account_id)
            start, length = arguments.get("offset", 0), arguments.get("length", 4000)
            text = memory["text"]
            return {**{k: v for k, v in memory.items() if k != "text"}, "text": text[start:start+length],
                    "totalChars": len(text), "nextOffset": start+length if start+length < len(text) else None}
        if name == "list_draft_versions":
            task = self.store.get_task(task_id)
            if task["accountId"] != account_id:
                raise ValueError("任务不属于当前账号")
            return {"currentArtifactId": task["currentArtifactId"],
                    "items": task["versions"][-arguments.get("limit", 5):]}
        if name == "read_artifact":
            obj = self.store.read_artifact(arguments["artifact_id"], account_id)
            text = obj["content"] if isinstance(obj["content"], str) else dumps(obj["content"])
            start, length = arguments.get("offset", 0), arguments.get("length", 6000)
            return {**{k: v for k, v in obj.items() if k != "content"}, "content": text[start:start+length], "totalChars": len(text), "nextOffset": start+length if start+length < len(text) else None}
        if name == "check_constraints":
            text = arguments["text"]
            violations = [{"type": "forbidden", "term": term, "position": text.index(term)} for term in arguments.get("forbidden", []) if term in text]
            if len(text) > arguments.get("max_chars", 100000):
                violations.append({"type": "length", "actual": len(text), "max": arguments["max_chars"]})
            return {"chars": len(text), "violations": violations, "passed": not violations}
        if name == "search_trends":
            from backend.services.topic_news import search_editorial_news, search_topic_news
            planned = config.get("_editorialQueries", [])
            limit = arguments.get("limit", 6)
            result = search_editorial_news(planned, limit) if planned else search_topic_news(arguments["query"], limit)
            items = []
            for item in result.get("items", []):
                artifact = self.store.artifact(account_id, task_id, "news_summary", item, provenance={"url": item.get("url"), "query": item.get("matchedQuery") or result["query"], "retrievedAt": time.time(), "verifiedFullText": False})
                items.append({**item, "id": artifact["id"], "sourceType": "news_summary", "verifiedFullText": False})
            return {**result, "items": items}
        if name == "fetch_post":
            platform = self.platform(arguments["url"])
            if platform == "web":
                return self._fetch_web(arguments, account_id, config, task_id)
            query, limit, mode = arguments["url"], 1, "fetch"
        else:
            platform, query, limit, mode = arguments["platform"], arguments["query"], arguments.get("limit", 3), "list"
        strategy = arguments.get("strategy", "auto")
        if arguments.get("session_id") and strategy in {"auto", "crawler"}:
            strategy = "gui"
        result, failures, expected_articles = None, [], 0
        if strategy in {"auto", "crawler"}:
            try:
                with CRAWLER_LOCK:
                    result = self._legacy(platform, query, limit, mode)
                expected_articles = int(result.get("articleCount") or 0)
                if not result.get("articles"):
                    raise ValueError(result.get("error") or "抓取器没有返回真实正文")
            except Exception as exc:
                failures.append(type(exc).__name__)
                if strategy == "crawler" or (platform != "zhihu" and mode != "fetch"):
                    raise ValueError("常规抓取未成功。知乎可切换 GUI；其他平台可手动导入真实样本。") from None
        if result is None or not result.get("articles"):
            if platform != "zhihu":
                if mode == "fetch":
                    return self._fetch_web(arguments, account_id, config, task_id, failures)
                raise ValueError("GUI/视觉采集试点目前仅支持知乎")
            history = {"history": True} if mode == "list" and arguments.get("history") else {}
            result = self.browser.collect(query, account_id, config, mode, limit,
                                          arguments.get("session_id"), strategy == "vision", **history)
            if mode == "list" and expected_articles and not any("zhuanlan.zhihu.com/p/" in item.get("url", "") for item in result.get("items", [])):
                result.update(status="failed", message=f"账号显示有 {expected_articles} 篇文章，但仍未取得文章样本；请继续采集或手动提供文章链接")
            articles = result.get("items", []) if mode == "fetch" else []
        else:
            articles = result["articles"][:limit]
            result = {"status": "completed", "method": "crawler", "items": articles, "author": result.get("author", ""),
                      "articleCount": result.get("articleCount")}
        return self._persist_posts(result, articles, account_id, task_id, failures)

    def _fetch_web(self, arguments, account_id, config, task_id, failures=None):
        from backend.agent.web import public_url, read_http_article
        url = public_url(arguments["url"])
        failures = list(failures or [])
        strategy = arguments.get("strategy", "auto")
        session_id = arguments.get("session_id")
        if strategy in {"auto", "crawler"} and not session_id:
            try:
                article = read_http_article(url)
            except (ValueError, OSError, httpx.HTTPError) as exc:
                failures.append("web_http:" + type(exc).__name__)
                if strategy == "crawler":
                    return {"status": "failed", "method": "web_http", "items": [], "fallbacks": failures,
                            "message": "常规读取没有取得原文，可使用 auto 或 gui 通过浏览器继续。"}
            else:
                result = {"status": "completed", "method": "web_http", "items": [article], "message": "已读取网页正文。"}
                return self._persist_posts(result, [article], account_id, task_id, failures)
        if task_id and failures:
            self.store.event(task_id, "tool_fallback", name="fetch_post", method="gui_web_dom", url=url)
        result = self.browser.collect_web(url, account_id, config, session_id, strategy == "vision")
        return self._persist_posts(result, result.get("items", []), account_id, task_id, failures)

    def _persist_posts(self, result, articles, account_id, task_id, failures):
        normalized = []
        for article in articles:
            content = article.get("content", "")
            if not content.strip():
                continue
            normalized_content = re.sub(r"\n{3,}", "\n\n", content.replace("\r\n", "\n")).strip()
            raw = dict(article)
            artifact = self.store.artifact(account_id, task_id, "post", raw, provenance={"url": article.get("url"), "method": result["method"], "retrievedAt": time.time(),
                                                                                       "fullTextRetrieved": article.get("fullTextRetrieved", False), "verifiedFullText": False})
            normalized.append({**{k: v for k, v in article.items() if k not in {"rawHtml", "content"}}, "content": normalized_content,
                               "artifactId": artifact["id"], "rawPreserved": True, "complete": article.get("complete", True)})
        if articles:
            result["items"] = normalized
        result["fallbacks"] = failures
        # Model callers get compact results; full raw artifacts remain available by ID.
        return result

    @staticmethod
    def platform(url):
        from backend.agent.web import public_url
        public_url(url)
        parsed = urlparse(url)
        host = parsed.hostname or ""
        for domain, platform in (("zhihu.com", "zhihu"), ("mp.weixin.qq.com", "wechat"), ("xiaohongshu.com", "xiaohongshu"), ("xhslink.com", "xiaohongshu")):
            if host == domain or host.endswith("."+domain):
                if parsed.scheme != "https":
                    raise ValueError("平台原文需要 HTTPS 链接")
                return platform
        return "web"

    @staticmethod
    def _legacy(platform, query, limit, mode):
        if platform == "zhihu":
            from backend.services.zhihu_crawler import search_and_scrape_zhihu
            return search_and_scrape_zhihu(query)
        if platform == "wechat":
            from backend.services.wechat_crawler import search_and_scrape_wechat
            return search_and_scrape_wechat(query)
        from backend.services.skill_a_service import SkillAService
        service = SkillAService()
        if mode == "fetch":
            text = service.fetch_viral_source(post_url=query)
        else:
            text = service.fetch_creator_style_samples(creator_url=query, max_notes=limit)
        return {"author": "", "articles": [{"url": query, "title": "采集样本", "content": text}]} if isinstance(text, str) and text else {"error": "没有可用正文"}
