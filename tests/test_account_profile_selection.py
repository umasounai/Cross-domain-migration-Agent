"""Regression checks for account naming and high-performing article samples."""
from backend.services.profile_store import account_project_name, build_extracted_profile, report_platform
from backend.services.zhihu_crawler import _content_to_article, _detect_crawl_target, rank_account_posts


def test_zhihu_historical_articles_outrank_answers_and_use_available_metrics():
    posts = [
        _content_to_article({"content_type": "answer", "content_text": "回答正文", "content_url": "https://www.zhihu.com/question/1/answer/2", "voteup_count": 9000}),
        _content_to_article({"content_type": "article", "content_text": "旧文章正文", "content_url": "https://zhuanlan.zhihu.com/p/1", "voteup_count": 100, "read_count": 50000}),
        _content_to_article({"content_type": "article", "content_text": "较新文章正文", "content_url": "https://zhuanlan.zhihu.com/p/2", "voteup_count": 200, "read_count": 10000}),
    ]
    ranked = rank_account_posts(posts)
    assert [post["url"] for post in ranked] == ["https://zhuanlan.zhihu.com/p/1", "https://zhuanlan.zhihu.com/p/2", "https://www.zhihu.com/question/1/answer/2"]
    assert ranked[0]["views"] == 50000


def test_account_name_uses_author_and_platform_without_url_or_date():
    metadata = {"mode": "search", "platform": "zhihu", "searchName": "https://www.zhihu.com/people/alice/posts",
                "articles": [{"author": "阿刁", "content": "文章"}]}
    profile = build_extracted_profile(metadata, {"positioning": "知识创作者"})
    assert profile["name"] == "阿刁-知乎"
    assert account_project_name("zhihu", "https://www.zhihu.com/people/alice", "阿刁") == "阿刁-知乎"
    assert report_platform({"name": "阿刁-知乎-2026-11-23"}) == "zhihu"


def test_profile_tab_url_uses_the_real_account_token():
    assert _detect_crawl_target("https://www.zhihu.com/people/liao-zhu-41/posts") == (
        "creator", "https://www.zhihu.com/people/liao-zhu-41")
    assert _detect_crawl_target("https://www.zhihu.com/people/liao-zhu-41/articles") == (
        "creator", "https://www.zhihu.com/people/liao-zhu-41")


def test_missing_known_articles_does_not_silently_analyze_answers(monkeypatch):
    import backend.services.zhihu_crawler as crawler
    targets = []
    monkeypatch.setattr(crawler, "_update_zhihu_config", lambda **kwargs: targets.append(kwargs))
    monkeypatch.setattr(crawler, "_run_zhihu_crawler", lambda *args: (["fixture.json"], None))
    monkeypatch.setattr(crawler, "_load_contents", lambda *args: [{
        "content_type": "answer", "content_text": "回答正文", "content_url": "https://www.zhihu.com/question/1/answer/2",
        "user_nickname": "目标账号"}])
    monkeypatch.setattr(crawler, "_creator_article_count", lambda: 12)
    result = crawler.search_and_scrape_zhihu("https://www.zhihu.com/people/target/posts")
    assert targets == [{"creator_urls": ["https://www.zhihu.com/people/target"]}]
    assert "12 篇文章" in result["error"]


def test_incomplete_crawl_does_not_accept_answer_files(monkeypatch):
    from types import SimpleNamespace
    import backend.services.zhihu_crawler as crawler
    monkeypatch.setattr(crawler, "_update_zhihu_config", lambda **kwargs: None)
    monkeypatch.setattr(crawler, "_run_zhihu_crawler", lambda *args: (["partial-answer.json"], SimpleNamespace(returncode=1)))
    result = crawler.search_and_scrape_zhihu("https://www.zhihu.com/people/target")
    assert "不能用部分回答" in result["error"]


def test_explicit_gui_collection_skips_the_crawler(tmp_path):
    from backend.agent.store import Store
    from backend.agent.tools import ToolRegistry

    class Browser:
        def collect(self, *args):
            return {"status": "completed", "method": "gui_dom", "observedAccount": "作者",
                    "items": [{"title": "历史文章", "url": "https://zhuanlan.zhihu.com/p/123"}]}

    registry = ToolRegistry(Store(tmp_path / "agent.sqlite3"), browser=Browser())
    registry._legacy = lambda *args: (_ for _ in ()).throw(AssertionError("GUI 模式不应调用常规爬虫"))
    result = registry.call("list_account_posts", {
        "platform": "zhihu", "query": "https://www.zhihu.com/people/author", "limit": 5, "strategy": "gui"}, "account")
    assert result["method"] == "gui_dom"
    assert result["items"][0]["title"] == "历史文章"
