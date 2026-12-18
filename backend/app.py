import http.server
import json
import os
import signal
import socket
import subprocess
import time
import urllib.parse
import threading
from pathlib import Path

from backend.services.llm_client import call_llm
from backend.services.profile_store import (
    build_extracted_profile,
    delete_profile,
    list_profiles,
    parse_llm_json,
    save_profile,
)
from backend.services.skill_a_service import SkillAService
from backend.services.topic_news import search_topic_news
from backend.services.wechat_crawler import search_and_scrape_wechat
from backend.services.zhihu_crawler import search_and_scrape_zhihu
from backend.settings import PORT, STATIC_DIR, STORAGE_DIR

_agent_runtime = None
_agent_init_lock = threading.Lock()


def get_agent_runtime():
    global _agent_runtime
    with _agent_init_lock:
        if _agent_runtime is None:
            from backend.agent.runtime import AgentRuntime
            _agent_runtime = AgentRuntime()
    return _agent_runtime


class ApiHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/list-profiles":
            self.write_json(list_profiles())
            return
        super().do_GET()

    def send_head(self):
        requested = Path(self.translate_path(self.path))
        resolved = requested.resolve()
        private_paths = ("agent_data", ".git", ".venv", ".codex", ".agents")
        if (
            any(resolved.is_relative_to(STATIC_DIR / part) for part in private_paths)
            or any(part.lower().startswith(".env") for part in (*requested.parts, *resolved.parts))
        ):
            self.send_error(403, "Private runtime data")
            return None
        return super().send_head()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            routes = {
                "/api/workspace/bootstrap": self.handle_workspace_bootstrap,
                "/api/workspace/project/create": self.handle_workspace_project_create,
                "/api/workspace/project/refresh": self.handle_workspace_project_refresh,
                "/api/workspace/project/get": self.handle_workspace_project_get,
                "/api/workspace/project/rename": self.handle_workspace_project_rename,
                "/api/workspace/project/pin": self.handle_workspace_project_pin,
                "/api/workspace/project/delete": self.handle_workspace_project_delete,
                "/api/workspace/project/resume": self.handle_workspace_project_resume,
                "/api/workspace/conversation/create": self.handle_workspace_conversation_create,
                "/api/workspace/conversation/get": self.handle_workspace_conversation_get,
                "/api/workspace/conversation/send": self.handle_workspace_conversation_send,
                "/api/save-profile": self.handle_save_profile,
                "/api/delete-profile": self.handle_delete_profile,
                "/api/skill-a/run": self.handle_skill_a_run,
                "/api/search-topic-news": self.handle_search_topic_news,
                "/api/scrape-wechat": self.handle_scrape_wechat,
                "/api/scrape-zhihu": self.handle_scrape_zhihu,
                "/api/extract-style": self.handle_extract_style,
                "/api/agent/tasks/create": self.handle_agent_create,
                "/api/agent/tasks/get": self.handle_agent_get,
                "/api/agent/tasks/list": self.handle_agent_list,
                "/api/agent/jobs/start": self.handle_agent_start,
                "/api/agent/jobs/get": self.handle_agent_job,
                "/api/agent/memory": self.handle_agent_memory,
                "/api/agent/accept": self.handle_agent_accept,
                "/api/agent/tools": self.handle_agent_tools,
            }
            handler = routes.get(path)
            if not handler:
                self.send_response(404)
                self.end_headers()
                return
            handler(self.read_json())
        except Exception as e:
            self.write_json({"status": "error", "message": str(e)}, status=500)

    def workspace(self):
        from backend.agent.workspace import Workspace
        return Workspace(get_agent_runtime())

    def handle_workspace_bootstrap(self, data):
        workspace = self.workspace()
        workspace.import_legacy()
        projects = []
        for project in workspace.data.projects():
            item = {k: project.get(k) for k in ("id", "accountId", "name", "platform", "status", "error", "analysisTaskId", "jobId", "pinned")}
            item["conversations"] = workspace.data.conversations(project["id"])
            projects.append(item)
        self.write_json({"projects": projects})

    def handle_workspace_project_create(self, data):
        workspace = self.workspace()
        project = workspace.create_project(data)
        job = workspace.runtime.start("project_analysis", {"projectId": project["id"], "taskId": project["analysisTaskId"], "config": data.get("config", {})})
        self.write_json({"project": project, "job": job}, status=202)

    def handle_workspace_project_refresh(self, data):
        workspace = self.workspace()
        project = workspace.refresh_project(data["projectId"])
        job = workspace.runtime.start("project_analysis", {"projectId": project["id"], "taskId": project["analysisTaskId"], "config": data.get("config", {})})
        self.write_json({"project": project, "job": job}, status=202)

    def handle_workspace_project_get(self, data):
        workspace = self.workspace()
        self.write_json({"project": workspace.project_view(data["projectId"]), "conversations": workspace.data.conversations(data["projectId"])})

    def handle_workspace_project_rename(self, data):
        self.write_json({"project": self.workspace().rename_project(data["projectId"], data.get("name"))})

    def handle_workspace_project_pin(self, data):
        self.write_json({"project": self.workspace().pin_project(data["projectId"], data.get("pinned"))})

    def handle_workspace_project_delete(self, data):
        self.write_json(self.workspace().delete_project(data["projectId"]))

    def handle_workspace_project_resume(self, data):
        workspace = self.workspace()
        project = workspace.data.project(data["projectId"])
        if project.get("jobId"):
            current = workspace.store.get_job(project["jobId"])
            if current["status"] in {"queued", "running"}:
                self.write_json({"job": current}, status=202)
                return
        job = workspace.runtime.start("project_analysis", {**data, "taskId": project["analysisTaskId"]})
        self.write_json({"job": job}, status=202)

    def handle_workspace_conversation_create(self, data):
        self.write_json(self.workspace().data.create_conversation(data["projectId"]))

    def handle_workspace_conversation_get(self, data):
        self.write_json(self.workspace().data.snapshot(data["conversationId"], data.get("after", 0)))

    def handle_workspace_conversation_send(self, data):
        workspace = self.workspace()
        task = workspace.submit_turn(data)
        if task.get("conversationJobId"):
            current = workspace.store.get_job(task["conversationJobId"])
            if current["status"] in {"queued", "running"} and current.get("turnId") == task["chatTurn"]["id"]:
                self.write_json({"job": current}, status=202)
                return
        job = workspace.runtime.start("conversation", {"conversationId": data["conversationId"], "turnId": task["chatTurn"]["id"], "taskId": task["id"], "config": data.get("config", {}), "resolution": data.get("resolution"), "restart": data.get("restart", False)})
        self.write_json({"job": job}, status=202)

    def handle_agent_create(self, data):
        if not isinstance(data.get("profile"), dict) or not data["profile"]:
            raise ValueError("请先提供账号画像")
        self.write_json(get_agent_runtime().store.create_task(data["profile"], str(data.get("topic", "")), data.get("skeleton"),
                        account_id=data.get("accountId"), tone=data.get("tone", "default"), insights=data.get("insights", "")))

    def handle_agent_get(self, data):
        store = get_agent_runtime().store
        task = store.get_task(data["taskId"])
        self.write_json({"task": task, "execution": store.execution_summary(task), "events": store.events(task["id"], data.get("after", 0)),
                         "draft": store.read_artifact(data.get("artifactId") or task["currentArtifactId"], task["accountId"])["content"] if data.get("artifactId") or task.get("currentArtifactId") else ""})

    def handle_agent_list(self, data):
        self.write_json({"items": get_agent_runtime().store.list_tasks(data["accountId"])})

    def handle_agent_start(self, data):
        self.write_json(get_agent_runtime().start(data["kind"], data.get("payload", {})), status=202)

    def handle_agent_job(self, data):
        self.write_json(get_agent_runtime().store.get_job(data["jobId"]))

    def handle_agent_memory(self, data):
        runtime = get_agent_runtime()
        store = runtime.store
        action, scope = data.get("action", "list"), data.get("scope", "external")
        if scope == "project":
            if action != "list":
                raise ValueError("项目静态记忆在此只读，请编辑 memory/PROJECT_MEMORY.md")
            self.write_json(runtime.context.project_memory.snapshot())
            return
        account = data["accountId"]
        if scope == "context":
            task_id = data["taskId"]
            if action == "list":
                result = store.context_memory(task_id, account)
            else:
                lock = runtime._lock(task_id)
                if not lock.acquire(blocking=False):
                    raise ValueError("任务正在执行，请在本步骤结束后编辑上下文内记忆")
                try:
                    if action == "save":
                        result = store.put_context_note(task_id, account, data["text"], data.get("key"))
                    elif action == "archive":
                        result = store.remove_context_note(task_id, account, data["key"])
                    else:
                        raise ValueError("未知上下文记忆操作")
                finally:
                    lock.release()
            self.write_json(result)
            return
        if scope != "external":
            raise ValueError("未知记忆层")
        if action == "save":
            result = store.put_memory(account, data["text"], data.get("key"))
        elif action == "archive":
            result = store.archive_memory(account, data["memoryId"])
        elif action == "list":
            result = {"layer": "external_file", "items": store.memories(account, limit=100)}
        elif action == "read":
            result = store.read_memory(data["memoryId"], account)
        else:
            raise ValueError("未知记忆操作")
        self.write_json(result)

    def handle_agent_accept(self, data):
        self.write_json(get_agent_runtime().feedback(data))

    def handle_agent_tools(self, data):
        self.write_json({"tools": get_agent_runtime().tools.definitions()})

    def read_json(self):
        content_length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(content_length) if content_length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def write_json(self, payload, status=200):
        self.send_response(status)
        self.send_header("Content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def handle_save_profile(self, data):
        self.write_json(save_profile(data))

    def handle_delete_profile(self, data):
        payload, status = delete_profile(data.get("filename"))
        self.write_json(payload, status=status)

    def handle_skill_a_run(self, data):
        from backend.agent.tools import CRAWLER_LOCK
        service = SkillAService(config=data.get("config", {}))
        with CRAWLER_LOCK:
            result = service.run(data.get("payload", {}))
        self.write_json(result)

    def handle_search_topic_news(self, data):
        result = search_topic_news(data.get("query", "").strip(), data.get("limit", 6))
        self.write_json({"status": "success", **result})

    def handle_scrape_wechat(self, data):
        query = data.get("query", "").strip()
        if not query:
            raise ValueError("查询参数不能为空")

        from backend.agent.tools import CRAWLER_LOCK
        with CRAWLER_LOCK:
            result = search_and_scrape_wechat(query)
        if isinstance(result, dict) and "error" in result:
            self.write_json({"status": "error", "message": result["error"]}, status=400)
            return
        if not result:
            self.write_json({
                "status": "error",
                "message": "未能爬取到公众号文章，请检查名称是否正确或尝试输入直接链接。",
            }, status=404)
            return

        self.write_json({
            "status": "success",
            "author": result["author"],
            "titles": result["titles"],
            "posts": result["posts"],
            "articles": result.get("articles", []),
            "profile_home_url": result.get("profile_home_url", ""),
        })

    def handle_scrape_zhihu(self, data):
        query = data.get("query", "").strip()
        if not query:
            raise ValueError("查询参数不能为空")

        from backend.agent.tools import CRAWLER_LOCK
        with CRAWLER_LOCK:
            result = search_and_scrape_zhihu(query)
        if isinstance(result, dict) and "error" in result:
            self.write_json({"status": "error", "message": result["error"]}, status=400)
            return
        if not result:
            self.write_json({
                "status": "error",
                "message": "未能抓取到知乎内容，请检查账号主页链接/ID 或内容链接是否正确。",
            }, status=404)
            return

        self.write_json({
            "status": "success",
            "author": result["author"],
            "titles": result["titles"],
            "posts": result["posts"],
            "articles": result.get("articles", []),
            "profile_home_url": result.get("profile_home_url", ""),
        })

    def handle_extract_style(self, data):
        metadata = data.get("metadata", {})
        if not str(metadata.get("posts", "")).strip():
            raise ValueError("风格分析必须提供真实帖子样本")
        llm_response = get_agent_runtime().one_shot({"stage": "style", "config": data.get("config", {}),
            "accountId": metadata.get("accountId", "analysis"), "prompt": data.get("userPrompt", ""), "system": data.get("systemPrompt", "")})["text"]
        parsed_profile = parse_llm_json(llm_response)
        if not isinstance(parsed_profile, dict) or not isinstance(parsed_profile.get("structure"), list):
            raise ValueError("画像结果格式错误，请重试")
        profile_obj = build_extracted_profile(metadata, parsed_profile)
        account_id, profile_obj["profile"] = get_agent_runtime().store.account(profile_obj["profile"], metadata.get("accountId") or profile_obj["id"])
        profile_obj["accountId"] = account_id
        profile_obj["profile"].update(platform=profile_obj["platform"], updatedAt=profile_obj["updatedAt"])
        save_profile(profile_obj)
        self.write_json(profile_obj)


class ReuseAddrHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    address_family = socket.AF_INET6


def kill_process_on_port(port):
    try:
        pids_raw = subprocess.check_output(["lsof", "-t", f"-i:{port}"]).decode("utf-8")
        pids = [int(pid) for pid in pids_raw.strip().split("\n") if pid.strip()]
        my_pid = os.getpid()
        for pid in pids:
            if pid == my_pid:
                continue
            print(f"Port {port} is occupied by PID {pid}. Terminating it to release the port...")
            try:
                os.kill(pid, signal.SIGKILL)
                for _ in range(30):
                    time.sleep(0.1)
                    try:
                        os.kill(pid, 0)
                    except OSError:
                        break
            except OSError:
                pass
        time.sleep(0.3)
    except subprocess.CalledProcessError:
        pass
    except Exception as e:
        print(f"Error checking/killing process on port {port}: {e}")


def run_server(port=PORT):
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    kill_process_on_port(port)
    httpd = ReuseAddrHTTPServer(("", port), ApiHandler)
    print(f"Custom server running at http://localhost:{port}")
    httpd.serve_forever()


if __name__ == "__main__":
    run_server()
