import http.server
import json
import os
import signal
import socket
import ssl
import subprocess
import time
import urllib.parse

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


try:
    ssl._create_default_https_context = ssl._create_unverified_context
except AttributeError:
    pass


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

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            routes = {
                "/api/save-profile": self.handle_save_profile,
                "/api/delete-profile": self.handle_delete_profile,
                "/api/skill-a/run": self.handle_skill_a_run,
                "/api/search-topic-news": self.handle_search_topic_news,
                "/api/scrape-wechat": self.handle_scrape_wechat,
                "/api/scrape-zhihu": self.handle_scrape_zhihu,
                "/api/extract-style": self.handle_extract_style,
            }
            handler = routes.get(path)
            if not handler:
                self.send_response(404)
                self.end_headers()
                return
            handler(self.read_json())
        except Exception as e:
            self.write_json({"status": "error", "message": str(e)}, status=500)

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
        service = SkillAService(config=data.get("config", {}))
        self.write_json(service.run(data.get("payload", {})))

    def handle_search_topic_news(self, data):
        result = search_topic_news(data.get("query", "").strip(), data.get("limit", 6), config=data.get("config", {}))
        self.write_json({"status": "success", **result})

    def handle_scrape_wechat(self, data):
        query = data.get("query", "").strip()
        if not query:
            raise ValueError("查询参数不能为空")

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
        config = data.get("config", {})
        llm_response = call_llm(
            config.get("provider"),
            config.get("modelName"),
            config.get("apiKey"),
            config.get("baseUrl"),
            data.get("userPrompt", ""),
            data.get("systemPrompt", ""),
        )
        parsed_profile = parse_llm_json(llm_response)
        profile_obj = build_extracted_profile(data.get("metadata", {}), parsed_profile)
        save_profile(profile_obj)
        self.write_json(profile_obj)


class ReuseAddrHTTPServer(http.server.HTTPServer):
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
