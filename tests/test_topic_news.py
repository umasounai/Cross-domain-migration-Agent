"""Regression coverage for recent, account-tailored web search."""
import asyncio
from datetime import date, datetime, timedelta
from io import BytesIO

import httpx
from fastmcp import Client

from backend import mcp_server
from backend.agent.store import Store
from backend.agent.tools import ToolRegistry
from backend.services import skill_a_service, topic_news


QUERY = "县城独立咖啡店 工作日复购 案例"


def bocha_page(title, path, published=""):
    return {
        "name": title,
        "url": f"https://industry.example/{path}",
        "siteName": "行业观察",
        "datePublished": str(published),
        "summary": "<b>关于工作日复购的公开案例</b>",
    }


def test_web_search_widens_and_deduplicates_recent_results(monkeypatch):
    monkeypatch.setenv("BOCHA_API_KEY", "fixture-key")
    windows = []

    def post(url, headers, json, timeout):
        assert url == topic_news.BOCHA_WEB_SEARCH
        assert headers["Authorization"] == "Bearer fixture-key"
        assert json["query"] == QUERY
        assert json["summary"] is True
        first, last = map(date.fromisoformat, json["freshness"].split(".."))
        days = (last - first).days + 1
        windows.append(days)
        recent = bocha_page("本周案例", "recent", last - timedelta(days=1))
        older = bocha_page("本月案例", "older", last - timedelta(days=20))
        stale = bocha_page("过期案例", "stale", last - timedelta(days=40))
        undated = bocha_page("未注明发布日期", "undated")
        renamed_duplicate = bocha_page("本周案例转载标题", "recent#section", last - timedelta(days=1))
        pages = [recent, undated, older, stale] if days == 7 else [older, renamed_duplicate, stale]
        return httpx.Response(200, json={"code": 200, "data": {"webPages": {"value": pages}}},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(topic_news.httpx, "post", post)
    result = topic_news.search_topic_news(QUERY)
    assert windows == [7, 30]
    assert result["windowDays"] == 30
    assert [item["title"] for item in result["items"]] == ["本周案例", "本月案例", "未注明发布日期"]
    assert result["items"][0]["source"] == "行业观察"
    assert result["items"][0]["snippet"] == "关于工作日复购的公开案例"
    assert result["items"][-1]["publishedAt"] == ""


def test_rss_falls_back_to_other_feed_without_trendradar(monkeypatch, tmp_path):
    monkeypatch.delenv("BOCHA_API_KEY", raising=False)
    monkeypatch.setattr(topic_news, "ROOT_DIR", tmp_path)
    today = datetime.now(topic_news.SEARCH_TIMEZONE).date()
    hosts = []

    def open_feed(request, timeout):
        hosts.append(request.host)
        if request.host == "www.bing.com":
            return BytesIO(b"<rss><channel></channel></rss>")
        return BytesIO(f"""<rss><channel><item>
        <title>复购案例</title><link>https://industry.example/rss</link>
        <pubDate>{today}</pubDate><source>行业观察</source></item></channel></rss>""".encode())

    monkeypatch.setattr(topic_news.urllib.request, "urlopen", open_feed)
    monkeypatch.setattr(topic_news, "search_local_trend_news", lambda *args: (_ for _ in ()).throw(AssertionError("unexpected local search")))
    result = topic_news.search_topic_news(QUERY, limit=1)
    assert hosts == ["www.bing.com", "news.google.com"]
    assert result["windowDays"] == 7
    assert result["items"][0]["publishedAt"] == str(today)


def test_month_search_failure_retains_week_results(monkeypatch):
    monkeypatch.setenv("BOCHA_API_KEY", "fixture-key")
    calls = []

    def bocha(query, limit, start, today, api_key):
        window = (today - start).days + 1
        calls.append(("bocha", window))
        if window == 30:
            raise httpx.ReadTimeout("fixture timeout")
        return [{"title": "复购案例", "url": "https://industry.example/source", "source": "行业观察",
                 "publishedAt": str(today), "snippet": "案例摘要"}]

    def rss(query, limit, start, today):
        calls.append(("rss", (today - start).days + 1))
        return "", [], True

    monkeypatch.setattr(topic_news, "_search_bocha", bocha)
    monkeypatch.setattr(topic_news, "_search_news_rss", rss)
    result = topic_news.search_topic_news(QUERY)
    assert calls == [("bocha", 7), ("bocha", 30), ("rss", 30)]
    assert result["items"][0]["title"] == "复购案例"
    assert "暂不可用" in result["error"]


def test_account_topics_widen_after_relevance_filter(monkeypatch):
    service = skill_a_service.SkillAService(config={"provider": "fixture"})
    requests = []

    def model(prompt):
        if '"queries"' in prompt:
            assert "县城独立咖啡店" in prompt and "工作日缺少回头客" in prompt
            return {"queries": [QUERY, QUERY]}
        return {"picks": [{"index": 3, "fitLevel": "高相关"}] if "复购案例" in prompt else []}

    def search(query, limit, *, days):
        requests.append((query, days))
        titles = ["连锁品牌甲", "连锁品牌乙", "连锁品牌丙"]
        if days == 30:
            titles.append("县城独立店工作日复购案例")
        return {"items": [
            {"title": title, "source": "行业观察", "url": f"https://industry.example/{i}", "publishedAt": "2026-11-20", "snippet": ""}
            for i, title in enumerate(titles)
        ]}

    def unexpected_trendradar():
        raise AssertionError("选题默认不应读取 TrendRadar")

    monkeypatch.setattr(service, "_call_llm_json", model)
    monkeypatch.setattr(service, "update_latest_trends", unexpected_trendradar)
    monkeypatch.setattr(skill_a_service, "search_topic_news", search)
    result = service.run_account_trends({
        "targetDomain": "县城独立咖啡店",
        "accountProfile": {"audience": "工作日缺少回头客的店主"},
    })["trendInsights"]
    assert requests == [(QUERY, 7), (QUERY, 30)]
    assert result["search_window_days"] == 30
    assert [item["title"] for item in result["items"]] == ["县城独立店工作日复购案例"]
    assert result["db_file"] == ""
    assert all("TrendRadar" not in log for log in service.logs)


def test_mcp_search_uses_local_bocha_configuration_and_keeps_source(monkeypatch, tmp_path):
    monkeypatch.delenv("BOCHA_API_KEY", raising=False)
    monkeypatch.setattr(topic_news, "ROOT_DIR", tmp_path)
    (tmp_path / ".env.local").write_text("BOCHA_API_KEY=fixture-key\n", encoding="utf-8")

    def bocha(query, limit, start, today, api_key):
        assert query == QUERY and api_key == "fixture-key"
        return [{"title": "复购案例", "url": "https://industry.example/source", "source": "行业观察",
                 "publishedAt": str(today), "snippet": "案例摘要"}]

    monkeypatch.setattr(topic_news, "_search_bocha", bocha)
    store = Store(tmp_path / "agent.sqlite3")
    registry = ToolRegistry(store)
    monkeypatch.setattr(mcp_server, "_registry", registry)

    async def call():
        async with Client(mcp_server.mcp) as client:
            return await client.call_tool("search_trends", {"account_id": "coffee", "query": QUERY, "limit": 1})

    try:
        result = asyncio.run(call()).data
        assert result["windowDays"] == 7
        assert result["source"] == "博查网页搜索"
        item, = result["items"]
        assert item["verifiedFullText"] is False
        artifact = store.read_artifact(item["id"], "coffee")
        assert artifact["provenance"]["query"] == QUERY
        assert artifact["provenance"]["url"] == item["url"]
    finally:
        registry.browser.close()
