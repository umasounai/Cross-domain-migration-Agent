"""Account setup and conditional conversation workflows, executed server-side."""
import hashlib
import time

from backend.agent.store import new_id
from backend.agent.editorial import HISTORY_LIMIT, author_key, editorial_profile, sample_excerpt, verified_history
from backend.agent.workspace_store import WorkspaceStore
from backend.services.profile_store import account_project_name, report_platform


def legacy_profile_warning(project):
    if project.get("platform") != "zhihu":
        return None
    editorial = editorial_profile(project.get("profile", {}))
    if editorial["excludedTitles"]:
        return f"旧画像含有 {len(editorial['excludedTitles'])} 篇未纳入作者样本的文章。新对话会按核对后的原文选题和写作；可重新采集扩大样本范围。"
    if project.get("profileArtifactId"):
        return None
    source = project.get("source", "").rstrip("/")
    articles = project.get("profile", {}).get("articles", [])
    if source.endswith(("/posts", "/answers", "/articles")):
        return "旧版采集可能把主页子路径当成账号标识；请重新分析账号。"
    if articles and not any(item.get("format") == "文章" for item in articles if isinstance(item, dict)):
        return "这份旧画像只依据回答，未覆盖历史文章；请重新分析账号。"
    return None


class Workspace:
    def __init__(self, runtime):
        self.runtime, self.store = runtime, runtime.store
        self.data = WorkspaceStore(self.store)

    def project_view(self, project_id):
        project = self.data.project(project_id)
        profile = project.get("profile", {})
        return {**project, "editorial": editorial_profile(profile),
                "profileWarning": legacy_profile_warning(project),
                "verifiedArticles": [{"title": item.get("title"), "format": item.get("format"),
                                      "views": item.get("views"), "likes": item.get("likes"),
                                      "comments": item.get("comments")}
                                     for item in verified_history(profile.get("articles", []), profile.get("authorName", ""))]}

    def create_project(self, payload):
        name = str(payload.get("name", "")).strip()
        source, posts = str(payload.get("source", "")).strip(), str(payload.get("posts", "")).strip()
        platform = payload.get("platform", "manual")
        if len(name) > 100 or platform not in {"zhihu", "wechat", "xiaohongshu", "manual"}:
            raise ValueError("账号名称过长或平台无效")
        if not source and not posts:
            raise ValueError("新项目需要账号链接或真实代表帖子，以便重新分析账号")
        if platform == "manual" and not posts:
            raise ValueError("手动导入需要真实代表帖子")
        if len(posts) > 40000:
            raise ValueError("代表帖子过长，请精简样本")
        project_id, account_id = new_id("project"), new_id("account")
        task = self.store.create_task({"id": account_id, "platform": platform, "persona": "待分析"}, name, account_id=account_id)
        task["purpose"] = "account_analysis"; self.store.save_task(task)
        return self.data.save_project({"id": project_id, "accountId": account_id, "name": account_project_name(platform, name), "platform": platform, "source": source,
            "manualPosts": posts, "strategy": payload.get("strategy") or ("gui" if platform == "zhihu" else "auto"), "status": "analyzing", "phase": "analyze" if posts else "collect",
            "samples": [{"title": "用户代表帖子", "content": posts}] if posts else [], "queue": None, "cursor": 0,
            "analysisTaskId": task["id"], "createdAt": time.time()})

    def rename_project(self, project_id, name):
        name = str(name or "").strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("项目名称须为 1–100 个字符")
        lock = self.runtime._lock("project:" + project_id)
        if not lock.acquire(blocking=False):
            raise ValueError("账号项目正在更新，请稍后重试")
        try:
            project = self.data.project(project_id)
            project.update(name=name, customName=True)
            return self.data.save_project(project)
        finally:
            lock.release()

    def pin_project(self, project_id, pinned):
        if not isinstance(pinned, bool):
            raise ValueError("置顶状态无效")
        lock = self.runtime._lock("project:" + project_id)
        if not lock.acquire(blocking=False):
            raise ValueError("账号项目正在更新，请稍后重试")
        try:
            project = self.data.project(project_id)
            project["pinned"] = pinned
            return self.data.save_project(project)
        finally:
            lock.release()

    def delete_project(self, project_id):
        lock = self.runtime._lock("project:" + project_id)
        if not lock.acquire(blocking=False):
            raise ValueError("账号项目正在更新，请稍后重试")
        try:
            project = self.data.project(project_id)
            task_ids = [project.get("analysisTaskId")]
            task_ids.extend(c["taskId"] for c in self.data.conversations(project_id))
            for task_id in filter(None, task_ids):
                try:
                    task = self.store.get_task(task_id)
                    job_id = task.get("conversationJobId") or (project.get("jobId") if task_id == project.get("analysisTaskId") else None)
                    if job_id and self.store.get_job(job_id)["status"] in {"queued", "running"}:
                        raise ValueError("账号仍有任务运行，请等待完成后删除")
                except ValueError as exc:
                    if "仍有任务运行" in str(exc):
                        raise
            return self.data.delete_project(project)
        finally:
            lock.release()

    def refresh_project(self, project_id):
        """Recollect a saved account so an older profile can use historical articles."""
        project = self.data.project(project_id)
        if project.get("status") != "ready":
            raise ValueError("请先完成当前账号分析")
        if project.get("platform") != "zhihu" or "/people/" not in project.get("source", ""):
            raise ValueError("目前只支持重新采集有账号链接的知乎项目")
        account_id = project["accountId"]
        profile = project.get("profile") or {"id": account_id, "platform": "zhihu", "persona": "待更新"}
        task = self.store.create_task(profile, project["name"], account_id=account_id)
        task["purpose"] = "account_analysis"
        self.store.save_task(task)
        project.update(status="analyzing", phase="collect", queue=None, cursor=0, samples=[], analysisTaskId=task["id"], strategy="gui")
        project.pop("error", None)
        project.pop("sessionId", None)
        project.pop("jobId", None)
        return self.data.save_project(project)

    def analyze_project(self, payload):
        project_id = payload["projectId"]
        lock = self.runtime._lock("project:"+project_id)
        if not lock.acquire(blocking=False):
            raise ValueError("账号正在分析，请等待完成")
        project = self.data.project(project_id)
        try:
            if project["status"] == "ready":
                return {"project": project}
            if str(payload.get("posts", "")).strip():
                if len(payload["posts"]) > 40000: raise ValueError("代表帖子过长，请精简样本")
                project.update(manualPosts=payload["posts"], samples=[{"title": "用户代表帖子", "content": payload["posts"]}], phase="analyze")
            project["status"] = "analyzing"; project.pop("error", None); self.data.save_project(project)
            config, account, task_id = payload.get("config", {}), project["accountId"], project["analysisTaskId"]
            if project["phase"] == "collect":
                if project["queue"] is None:
                    limit = 10 if project["platform"] == "zhihu" else 5
                    args = {"platform": project["platform"], "query": project["source"], "limit": limit, "strategy": project["strategy"]}
                    if project["platform"] == "zhihu":
                        args["history"] = True
                    if project.get("sessionId"): args["session_id"] = project["sessionId"]
                    result = self.runtime.tools.call("list_account_posts", args, account, config, task_id)
                    if result.get("status") in {"needs_human", "failed"} or (result.get("status") == "exhausted" and not result.get("items")):
                        return self._pause_project(project, result)
                    project["queue"] = result.get("items", [])[:limit]
                    project["observedName"] = result.get("author") or result.get("observedAccount") or ""
                    project.pop("sessionId", None); self.data.save_project(project)
                while project["cursor"] < len(project["queue"]):
                    item = project["queue"][project["cursor"]]
                    if item.get("content"):
                        samples = [item]
                    else:
                        args = {"url": item["url"], "strategy": project["strategy"]}
                        if project.get("sessionId"): args["session_id"] = project["sessionId"]
                        result = self.runtime.tools.call("fetch_post", args, account, config, task_id)
                        if result.get("status") in {"needs_human", "exhausted", "failed"}:
                            return self._pause_project(project, result)
                        samples = result.get("items", [])
                    observed = author_key(project.get("observedName"))
                    project["samples"].extend(s for s in samples if s.get("content") and
                                              (not observed or not author_key(s.get("author")) or author_key(s["author"]) == observed))
                    project["cursor"] += 1; project.pop("sessionId", None); self.data.save_project(project)
                project["phase"] = "analyze"; self.data.save_project(project)
            prior = project.get("profile", {})
            observed = project.get("observedName") or prior.get("authorName", "")
            history = verified_history([*project["samples"], *prior.get("articles", [])], observed)
            if not history:
                raise ValueError("没有取得真实样本，请补充代表帖子后继续")
            authors = [s.get("author") for s in history]
            project["name"] = account_project_name(project["platform"], project.get("observedName"), *authors, project.get("name"))
            sample_limit = min(len(history), HISTORY_LIMIT)
            bytes_per_sample = min(12000, 34000 // sample_limit)
            posts = "\n\n---\n\n".join(
                f"标题：{str(s.get('title', ''))[:160]}\n形式：{s.get('format', '未知')}\n浏览量：{s.get('views') if s.get('views') is not None else '未取得'}"
                f"\n赞同：{s.get('likes', '未取得')}\n评论：{s.get('comments', '未取得')}\n发表：{s.get('publish_time') or s.get('publishedAt') or '未取得'}"
                f"\n来源：{str(s.get('url', '用户提供'))[:250]}\n正文：\n{sample_excerpt(s['content'], bytes_per_sample)}"
                for s in history[:sample_limit])
            posts = posts[:40000]
            if not posts.strip():
                raise ValueError("没有取得真实样本，请补充代表帖子后继续")
            result = self.runtime.tools.call("analyze_account_style", {"posts": posts, "positioning": project["name"], "platform": project["platform"]}, account, config, task_id)
            profile = {**result["profile"], "id": account, "accountId": account, "authorName": observed,
                       "articles": history, "updatedAt": time.time()}
            self.store.account(profile, account)
            project.update(status="ready", phase="done", profile=profile, profileArtifactId=result["artifactId"])
            project.pop("profileWarning", None)
            self.data.save_project(project)
            return {"project": project}
        except Exception as exc:
            project.update(status="failed", error=str(exc)[:800]); self.data.save_project(project)
            raise
        finally:
            lock.release()

    def _pause_project(self, project, result):
        project.update(status="needs_human", sessionId=result.get("sessionId"), error=result.get("message", "请处理采集浏览器后继续"))
        self.data.save_project(project)
        return {"status": "needs_human", "message": project["error"], "project": project}

    def submit_turn(self, payload):
        conversation = self.data.conversation(payload["conversationId"])
        lock = self.runtime._lock("conversation:"+conversation["id"])
        if not lock.acquire(blocking=False):
            raise ValueError("此对话正在处理回复")
        try:
            project = self.data.project(conversation["projectId"])
            if project["status"] != "ready": raise ValueError("请先完成项目账号分析")
            if payload.get("resume"):
                task = self.store.get_task(conversation["taskId"])
                if not task.get("chatTurn") or (payload.get("turnId") and payload["turnId"] != task["chatTurn"]["id"]):
                    raise ValueError("没有匹配的可继续回复")
            else:
                request = str(payload.get("requestId", ""))
                if not 1 <= len(request) <= 80: raise ValueError("缺少有效的消息 ID")
                if payload.get("remember") and len(str(payload.get("text", ""))) > 8000:
                    raise ValueError("长期偏好请精简到 8000 字以内")
                task = self.data.begin_turn(conversation["id"], payload.get("text", ""), request)
                task["profile"] = project["profile"]
                if not task["chatTurn"].get("memoryEvaluated"):
                    outcome = self.store.memory.from_feedback(project["accountId"], task["chatTurn"]["input"],
                                                              task["id"], bool(payload.get("remember")))
                    if outcome["operation"] != "NOOP":
                        self.store.event(task["id"], "memory_update", operation=outcome["operation"],
                                         memoryId=outcome.get("id"), turnId=request)
                    task["chatTurn"]["memoryEvaluated"] = True
                self.store.save_task(task)
            return task
        finally:
            lock.release()

    def run_turn(self, payload):
        conversation = self.data.conversation(payload["conversationId"])
        lock = self.runtime._lock("conversation:"+conversation["id"])
        if not lock.acquire(blocking=False): raise ValueError("此对话已有正在运行的回复")
        try:
            task = self.store.get_task(conversation["taskId"])
            turn = task.get("chatTurn")
            if not turn or (payload.get("turnId") and payload["turnId"] != turn["id"]):
                raise ValueError("对话消息已变化，请刷新后继续")
            from backend.agent.graph import AgentGraph
            return AgentGraph(self.runtime).run(conversation, task, payload)
        finally:
            lock.release()

    def import_legacy(self):
        """Expose existing analyzed accounts without reanalyzing or deleting them."""
        from backend.services.profile_store import list_profiles
        existing = {}
        for project in self.data.projects():
            authors = [item.get("author") for item in project.get("profile", {}).get("articles", []) if isinstance(item, dict)]
            canonical = account_project_name(project.get("platform", "manual"), project.get("name"), *authors)
            warning = legacy_profile_warning(project)
            if warning != project.get("profileWarning"):
                if warning: project["profileWarning"] = warning
                else: project.pop("profileWarning", None)
                self.data.save_project(project)
            if not project.get("customName") and project.get("name") != canonical:
                project["name"] = canonical
                self.data.save_project(project)
            existing[project["accountId"]] = project
        deleted_accounts = self.data.deleted_accounts()
        for report in list_profiles():
            profile = report.get("profile")
            if not isinstance(profile, dict) or not profile: continue
            account = report.get("accountId") or profile.get("accountId") or report.get("id")
            if not account or account in deleted_accounts: continue
            if account in existing:
                project = existing[account]
                if project.get("imported") and not project.get("customName") and not project.get("profileArtifactId") and project.get("name") != report["name"]:
                    project["name"] = report["name"]
                    project["platform"] = report_platform(report)
                    warning = legacy_profile_warning(project)
                    if warning: project["profileWarning"] = warning
                    self.data.save_project(project)
                continue
            project = {"id": "project_"+hashlib.sha256(account.encode()).hexdigest()[:24], "accountId": account,
                "name": report["name"], "platform": report_platform(report), "source": report.get("searchName", ""),
                "status": "ready", "phase": "done", "profile": {**profile, "id": account, "accountId": account, "articles": report.get("articles", [])}, "imported": True, "createdAt": time.time()}
            warning = legacy_profile_warning(project)
            if warning: project["profileWarning"] = warning
            self.data.save_project(project); existing[account] = project
