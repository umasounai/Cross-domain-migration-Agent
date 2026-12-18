"""Run with .venv/bin/python -m backend.mcp_server (stdio by default)."""
import os

from fastmcp import FastMCP

from backend.agent.store import Store
from backend.agent.tools import ToolRegistry, invoke_tool


mcp = FastMCP("X-Transfer", instructions="个性化创作工具。account_id 必须使用目标账号自己的ID；遇到 needs_human 时停止并交给用户处理。")
_registry = None


def registry():
    global _registry
    if _registry is None:
        _registry = ToolRegistry(Store())
    return _registry


def invoke(name, account_id, args, task_id=None):
    config = {"provider": os.getenv("XTRANSFER_LLM_PROVIDER", "openai"), "modelName": os.getenv("XTRANSFER_LLM_MODEL", ""),
              "apiKey": os.getenv("XTRANSFER_LLM_API_KEY", ""), "baseUrl": os.getenv("XTRANSFER_LLM_BASE_URL", "")}
    return invoke_tool(registry(), name, args, account_id, config, task_id)


@mcp.tool
def list_account_posts(account_id: str, platform: str, query: str, limit: int = 3, strategy: str = "auto",
                       session_id: str = "", history: bool = False) -> dict:
    """发现真实历史帖子。GUI/vision 仅支持知乎；需要登录时返回可恢复的 sessionId。"""
    return invoke("list_account_posts", account_id, dict(platform=platform, query=query, limit=limit,
                  strategy=strategy, session_id=session_id, history=history))


@mcp.tool
def fetch_post(account_id: str, url: str, strategy: str = "auto", session_id: str = "") -> dict:
    """读取公开网页或平台原文；auto 失败后转 GUI，遇登录验证返回可继续的 sessionId。"""
    return invoke("fetch_post", account_id, dict(url=url, strategy=strategy, session_id=session_id))


@mcp.tool
def search_trends(account_id: str, query: str, limit: int = 6) -> dict:
    """查询公开网页和案例，先查近 7 天，线索不足再查近 30 天。返回链接、摘要和可取得的发布日期。"""
    return invoke("search_trends", account_id, dict(query=query, limit=limit))


@mcp.tool
def retrieve_memory(account_id: str, query: str = "", limit: int = 6) -> dict:
    """检索账号外部记忆文件的摘要与指针索引，不加载全文。"""
    return invoke("retrieve_memory", account_id, dict(query=query, limit=limit))


@mcp.tool
def retrieve_sources(account_id: str, query: str, limit: int = 5) -> dict:
    """检索当前账号历史文章和参考正文的相关片段，返回原文位置及来源。"""
    return invoke("retrieve_sources", account_id, dict(query=query, limit=limit))


@mcp.tool
def read_memory(account_id: str, memory_id: str, offset: int = 0, length: int = 4000) -> dict:
    """按记忆ID分段读取外部文件正文，并校验账号、版本和文件完整性。"""
    return invoke("read_memory", account_id, dict(memory_id=memory_id, offset=offset, length=length))


@mcp.tool
def read_artifact(account_id: str, artifact_id: str, offset: int = 0, length: int = 6000) -> dict:
    """按材料ID与字符偏移读取原文或稿件；禁止跨账号读取。"""
    return invoke("read_artifact", account_id, dict(artifact_id=artifact_id, offset=offset, length=length))


@mcp.tool
def list_draft_versions(account_id: str, task_id: str, limit: int = 5) -> dict:
    """列出当前任务稿件版本的 ID、阶段和生成时间。"""
    return invoke("list_draft_versions", account_id, {"limit": limit}, task_id)


@mcp.tool
def check_constraints(account_id: str, text: str, max_chars: int = 100000, forbidden: list[str] | None = None) -> dict:
    """检查字数与禁用词；不检查事实真伪。"""
    return invoke("check_constraints", account_id, dict(text=text, max_chars=max_chars, forbidden=forbidden or []))


@mcp.tool
def analyze_account_style(account_id: str, posts: str, positioning: str = "", platform: str = "manual") -> dict:
    """用真实帖子重新分析账号画像；需要配置模型，结果保留样本溯源。"""
    return invoke("analyze_account_style", account_id, dict(posts=posts, positioning=positioning, platform=platform))


@mcp.tool
def decompose_reference(account_id: str, text: str, title: str = "") -> dict:
    """按需解构参考内容的钩子、结构和传播机制，保存可读取的分析材料。"""
    return invoke("decompose_reference", account_id, dict(text=text, title=title))


@mcp.resource("xtransfer://accounts/{account_id}/memories")
def account_memories(account_id: str) -> dict:
    """当前账号有效的外部文件记忆指针索引。"""
    return {"items": registry().store.memory_index(account_id, limit=100)}


@mcp.resource("xtransfer://accounts/{account_id}/memories/{memory_id}")
def memory_document(account_id: str, memory_id: str) -> dict:
    """显式读取当前账号的一份外部记忆正文。"""
    return registry().store.read_memory(memory_id, account_id)


@mcp.resource("xtransfer://accounts/{account_id}/tasks/{task_id}/context")
def task_context_memory(account_id: str, task_id: str) -> dict:
    """当前任务的上下文内记忆，不会自动成为跨任务记忆。"""
    return registry().store.context_memory(task_id, account_id)


@mcp.resource("xtransfer://project/memory")
def project_static_memory() -> dict:
    """项目级静态记忆的只读快照。"""
    from backend.agent.memory import ProjectMemory
    return ProjectMemory().snapshot()


@mcp.resource("xtransfer://accounts/{account_id}/artifacts/{artifact_id}")
def artifact_resource(account_id: str, artifact_id: str) -> dict:
    """账号作用域内的原始材料。"""
    return registry().store.read_artifact(artifact_id, account_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
