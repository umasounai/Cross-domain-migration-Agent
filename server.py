import http.server
import json
import os
import urllib.parse
import urllib.request
import urllib.error
import time
import datetime
import re
import html
import ssl
import glob
import sqlite3
from bs4 import BeautifulSoup
import random
import xml.etree.ElementTree as ET

try:
    ssl._create_default_https_context = ssl._create_unverified_context
except AttributeError:
    pass

PORT = 8010
DIRECTORY = "."
STORAGE_DIR = "style_extraction"

from wechat_crawler import search_and_scrape_wechat
from skill_a_service import SkillAService
from skill_a_service import TRENDRADAR_DIR


def search_topic_news(query, limit=6):
    query = (query or '').strip()
    if not query:
        raise Exception("搜索话题不能为空")

    limit = max(1, min(int(limit or 6), 10))
    endpoints = [
        (
            "Bing News RSS",
            "https://www.bing.com/news/search?" + urllib.parse.urlencode({
                "q": query,
                "format": "rss",
                "mkt": "zh-CN",
                "setlang": "zh-CN",
            }),
        ),
        (
            "Google News RSS",
            "https://news.google.com/rss/search?" + urllib.parse.urlencode({
                "q": query,
                "hl": "zh-CN",
                "gl": "CN",
                "ceid": "CN:zh-Hans",
            }),
        ),
    ]

    last_error = ""
    root = None
    source_name = ""
    for name, endpoint in endpoints:
        try:
            req = urllib.request.Request(endpoint, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
            })
            with urllib.request.urlopen(req, timeout=5) as response:
                xml_text = response.read().decode("utf-8", errors="ignore").lstrip()
            if not xml_text.startswith("<"):
                raise ValueError("搜索服务返回的不是 RSS/XML")
            root = ET.fromstring(xml_text)
            source_name = name
            break
        except Exception as e:
            last_error = str(e)

    if root is None:
        fallback = search_local_trend_news(query, limit)
        fallback["error"] = f"实时 RSS 暂不可用，已回退到 TrendRadar 本地热点库: {last_error}"
        return fallback

    channel = root.find("channel")
    items = []
    if channel is not None:
        for item in channel.findall("item")[:limit]:
            title = html.unescape(item.findtext("title") or "").strip()
            link = html.unescape(item.findtext("link") or "").strip()
            pub_date = html.unescape(item.findtext("pubDate") or "").strip()
            desc_raw = item.findtext("description") or ""
            desc = re.sub(r"<[^>]+>", "", html.unescape(desc_raw)).strip()
            source = ""
            source_el = item.find("{http://www.bing.com/news/search}source")
            if source_el is not None and source_el.text:
                source = html.unescape(source_el.text).strip()
            items.append({
                "title": title,
                "url": link,
                "source": source or "Bing News",
                "publishedAt": pub_date,
                "snippet": desc,
            })

    if not items:
        fallback = search_local_trend_news(query, limit)
        fallback["error"] = "实时 RSS 没有返回可用结果，已回退到 TrendRadar 本地热点库"
        return fallback

    return {
        "query": query,
        "source": source_name,
        "items": items,
    }


def search_local_trend_news(query, limit=6):
    terms = [x for x in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,16}", query or "") if x]
    paths = []
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "news", "*.db")))
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "sqlite", "*.db")))
    db_files = sorted(set(paths), key=os.path.getmtime, reverse=True)
    results = []

    for db_path in db_files[:5]:
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            table_names = [row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            if "news_items" not in table_names:
                conn.close()
                continue
            rows = cur.execute(
                """
                SELECT n.title, n.platform_id, n.rank, n.url, n.mobile_url,
                       COALESCE(p.name, n.platform_id) AS platform_name
                FROM news_items n
                LEFT JOIN platforms p ON p.id = n.platform_id
                ORDER BY n.rank ASC, n.id ASC
                LIMIT 300
                """
            ).fetchall()
            conn.close()
            for row in rows:
                title = row["title"] or ""
                score = sum(1 for term in terms if term.lower() in title.lower())
                if score <= 0:
                    continue
                results.append({
                    "title": title,
                    "url": row["url"] or row["mobile_url"] or "",
                    "source": row["platform_name"] or row["platform_id"] or "TrendRadar",
                    "publishedAt": os.path.basename(db_path).replace(".db", ""),
                    "snippet": f"TrendRadar 本地热点库匹配 {score} 个话题关键词，热榜排名 #{row['rank']}",
                    "_score": score,
                    "_rank": int(row["rank"] or 999),
                })
        except Exception:
            continue

    results.sort(key=lambda item: (-item["_score"], item["_rank"]))
    for item in results:
        item.pop("_score", None)
        item.pop("_rank", None)
    return {
        "query": query,
        "source": "TrendRadar Local DB",
        "items": results[:limit],
    }


def call_llm(provider, model, key, url, prompt, system_instruction=""):
    if provider == 'mock':
        return json.dumps({
            "positioning": "测试定位：探讨核心领域或品牌定位",
            "persona": "测试人设：博主展现出的语气形象特征",
            "audience": "测试受众：核心目标群体和读者群画像",
            "content": "测试内容：主要探讨的话题和主题内容",
            "language": "测试语言：常用语气、句式和修辞等风格",
            "visual": "测试视觉：粗体高亮或表情符号的使用特点",
            "emotion": "测试情绪：让人产生什么情绪价值和感觉",
            "structure": ["步骤1", "步骤2", "步骤3"],
            "interaction": "测试互动：开头和结尾如何吸引和调动读者",
            "conversion": "测试转化：变现的路径与商业闭环机制"
        }, ensure_ascii=False)

    if not model:
        if provider == 'gemini': model = 'gemini-2.5-flash'
        elif provider == 'openai': model = 'gpt-4o-mini'
        elif provider == 'anthropic': model = 'claude-3-5-sonnet-latest'
        elif provider == 'deepseek': model = 'deepseek-chat'
        else: model = ''

    if provider == 'gemini':
        base_url = url.rstrip('/') if url else 'https://generativelanguage.googleapis.com'
        endpoint = f"{base_url}/v1beta/models/{model}:generateContent?key={key}"
        payload = {
            "contents": [{"parts": [{"text": f"{system_instruction}\n\n{prompt}"}]}]
        }
        headers = {'Content-Type': 'application/json'}
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
        
    elif provider in ('openai', 'deepseek', 'custom'):
        endpoint = "https://api.openai.com/v1/chat/completions"
        if provider == 'deepseek':
            endpoint = "https://api.deepseek.com/chat/completions"
        
        if provider == 'custom':
            endpoint = url
        elif url:
            clean_url = url.rstrip('/')
            if not clean_url.endswith('/chat/completions'):
                endpoint = f"{clean_url}/v1/chat/completions" if provider == 'openai' else f"{clean_url}/chat/completions"
            else:
                endpoint = url
                
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.7
        }
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {key}'
        }
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
        
    elif provider == 'anthropic':
        endpoint = url if url else "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 4000,
            "system": system_instruction,
            "messages": [{"role": "user", "content": prompt}]
        }
        headers = {
            'content-type': 'application/json',
            'x-api-key': key,
            'anthropic-version': '2023-06-01'
        }
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
    else:
        raise Exception("Unsupported provider")

    try:
        with urllib.request.urlopen(req) as response:
            res_data = json.loads(response.read().decode('utf-8'))
            if provider == 'gemini':
                return res_data['candidates'][0]['content']['parts'][0]['text']
            elif provider in ('openai', 'deepseek', 'custom'):
                return res_data['choices'][0]['message']['content']
            elif provider == 'anthropic':
                return res_data['content'][0]['text']
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8')
        try:
            err_json = json.loads(error_body)
            msg = err_json.get('error', {}).get('message', error_body)
        except Exception:
            msg = error_body
        raise Exception(f"{msg}")


class CustomHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def end_headers(self):
        # Enable CORS headers for development/testing flexibility
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        # Disable caching for local development to ensure updates are reflected instantly
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()


    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)
        
        if parsed_url.path == '/api/save-profile':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                profile_id = data.get('id')
                name = data.get('name', 'untitled')
                
                # Sanitize filename to remove unsafe characters
                filename = "".join(c for c in name if c.isalnum() or c in ('-', '_')).rstrip()
                if not filename:
                    filename = profile_id
                
                if not os.path.exists(STORAGE_DIR):
                    os.makedirs(STORAGE_DIR)
                
                filepath = os.path.join(STORAGE_DIR, f"{filename}.json")
                
                # Write file directly to workspace filesystem
                with open(filepath, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success", "id": profile_id, "filename": filename}).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode('utf-8'))
                
        elif parsed_url.path == '/api/delete-profile':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                filename = data.get('filename')
                if not filename:
                    raise Exception("文件名必填")
                
                filepath = os.path.join(STORAGE_DIR, f"{filename}.json")
                if os.path.exists(filepath):
                    os.remove(filepath)
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "success"}).encode('utf-8'))
                else:
                    self.send_response(404)
                    self.send_header('Content-type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": "未找到对应的文件"}).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode('utf-8'))

        elif parsed_url.path == '/api/skill-a/run':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                config = data.get('config', {})
                payload = data.get('payload', {})

                service = SkillAService(config=config)
                result = service.run(payload)

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "error",
                    "message": str(e)
                }, ensure_ascii=False).encode('utf-8'))

        elif parsed_url.path == '/api/skill-a/account':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                config = data.get('config', {})
                payload = data.get('payload', {})

                service = SkillAService(config=config)
                result = service.extract_account_profile(payload)

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "error",
                    "message": str(e)
                }, ensure_ascii=False).encode('utf-8'))

        elif parsed_url.path == '/api/skill-a/post-trends':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                config = data.get('config', {})
                payload = data.get('payload', {})

                service = SkillAService(config=config)
                result = service.extract_post_and_trends(payload)
                if hasattr(service, "_attach_recommended_trends_to_topics"):
                    result["topicOptions"] = service._attach_recommended_trends_to_topics(
                        result.get("topicOptions", []),
                        result.get("trendInsights", {}).get("recommended_items", []),
                    )

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "error",
                    "message": str(e)
                }, ensure_ascii=False).encode('utf-8'))

        elif parsed_url.path == '/api/search-topic-news':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                query = data.get('query', '').strip()
                limit = data.get('limit', 6)
                result = search_topic_news(query, limit)

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "success",
                    **result
                }, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "error",
                    "message": str(e)
                }, ensure_ascii=False).encode('utf-8'))
                
        elif parsed_url.path == '/api/scrape-wechat':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                query = data.get('query', '').strip()
                if not query:
                    raise Exception("查询参数不能为空")
                
                result = search_and_scrape_wechat(query)
                if result:
                    if isinstance(result, dict) and "error" in result:
                        self.send_response(400)
                        self.send_header('Content-type', 'application/json')
                        self.end_headers()
                        self.wfile.write(json.dumps({
                            "status": "error",
                            "message": result["error"]
                        }, ensure_ascii=False).encode('utf-8'))
                    else:
                        self.send_response(200)
                        self.send_header('Content-type', 'application/json')
                        self.end_headers()
                        self.wfile.write(json.dumps({
                            "status": "success",
                            "author": result["author"],
                            "titles": result["titles"],
                            "posts": result["posts"],
                            "articles": result.get("articles", []),
                            "profile_home_url": result.get("profile_home_url", "")
                        }, ensure_ascii=False).encode('utf-8'))
                else:
                    self.send_response(404)
                    self.send_header('Content-type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "status": "error",
                        "message": "未能爬取到公众号文章，请检查名称是否正确或尝试输入直接链接。"
                    }, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "status": "error",
                    "message": str(e)
                }, ensure_ascii=False).encode('utf-8'))
                
        elif parsed_url.path == '/api/extract-style':
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode('utf-8'))
                config = data.get('config', {})
                system_prompt = data.get('systemPrompt', '')
                user_prompt = data.get('userPrompt', '')
                metadata = data.get('metadata', {})
                
                provider = config.get('provider')
                model = config.get('modelName')
                key = config.get('apiKey')
                url = config.get('baseUrl')
                
                # Make the LLM call from python backend
                llm_response = call_llm(provider, model, key, url, user_prompt, system_prompt)
                
                # Parse the response as JSON (handles ```json ... ``` wrapper)
                clean_res = llm_response.strip()
                if '```json' in clean_res:
                    clean_res = clean_res.split('```json')[1].split('```')[0].strip()
                elif '```' in clean_res:
                    clean_res = clean_res.split('```')[1].split('```')[0].strip()
                
                parsed_profile = json.loads(clean_res)
                
                # Determine profile name
                date_str = datetime.date.today().isoformat()
                platform = metadata.get('platform', 'WeChat')
                if platform == 'wechat': platform_name = '微信公众号'
                elif platform == 'xiaohongshu': platform_name = '小红书'
                elif platform == 'zhihu': platform_name = '知乎'
                else: platform_name = platform
                
                mode = metadata.get('mode', 'manual')
                if mode == 'search':
                    account_name = metadata.get('searchName', '').strip()
                else:
                    account_name = metadata.get('niche', '').strip() or parsed_profile.get('positioning', '')[:10] or '未命名'
                
                if not account_name:
                    account_name = '未命名'
                    
                name = f"{account_name}-{platform_name}-{date_str}"
                
                # Sanitize filename
                filename = "".join(c for c in name if c.isalnum() or c in ('-', '_')).rstrip()
                if not filename:
                    filename = f"profile-{int(time.time() * 1000)}"
                
                profile_id = f"profile-{int(time.time() * 1000)}"
                
                profile_obj = {
                    "id": profile_id,
                    "name": name,
                    "niche": metadata.get('niche', ''),
                    "posts": metadata.get('posts', ''),
                    "searchName": metadata.get('searchName', ''),
                    "articles": metadata.get('articles', []),
                    "profile": parsed_profile,
                    "updatedAt": int(time.time() * 1000),
                    "filename": filename
                }
                
                # Save directly to workspace directory
                if not os.path.exists(STORAGE_DIR):
                    os.makedirs(STORAGE_DIR)
                
                filepath = os.path.join(STORAGE_DIR, f"{filename}.json")
                with open(filepath, 'w', encoding='utf-8') as f:
                    json.dump(profile_obj, f, ensure_ascii=False, indent=2)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(profile_obj, ensure_ascii=False).encode('utf-8'))
                
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode('utf-8'))
        else:
            self.send_response(404)
            self.end_headers()

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        
        if parsed_url.path == '/api/list-profiles':
            try:
                profiles = []
                if os.path.exists(STORAGE_DIR):
                    for file in os.listdir(STORAGE_DIR):
                        if file.endswith('.json'):
                            filepath = os.path.join(STORAGE_DIR, file)
                            try:
                                with open(filepath, 'r', encoding='utf-8') as f:
                                    profile_data = json.load(f)
                                    # Cache filename for deletions later
                                    profile_data['filename'] = os.path.splitext(file)[0]
                                    profiles.append(profile_data)
                            except Exception as parse_err:
                                print(f"Error parsing file {file}: {parse_err}")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(profiles, ensure_ascii=False).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}).encode('utf-8'))
        else:
            # Fall back to default static asset serving
            super().do_GET()

def kill_process_on_port(port):
    import subprocess
    import signal
    try:
        # Use lsof to find PIDs of processes listening on the port
        pids_str = subprocess.check_output(["lsof", "-t", f"-i:{port}"]).decode('utf-8')
        pids = [int(pid) for pid in pids_str.strip().split('\n') if pid.strip()]
        
        my_pid = os.getpid()
        for pid in pids:
            if pid != my_pid:
                print(f"Port {port} is occupied by PID {pid}. Terminating it to release the port...")
                try:
                    os.kill(pid, signal.SIGKILL)
                    # Wait for the process to be fully terminated
                    for _ in range(30):
                        time.sleep(0.1)
                        try:
                            os.kill(pid, 0)  # Throws OSError if the process is dead
                        except OSError:
                            break
                except OSError:
                    pass
        # Give the OS a final brief moment to release the socket
        time.sleep(0.3)
    except subprocess.CalledProcessError:
        # lsof exits with code 1 if no process is found on the port
        pass
    except Exception as e:
        print(f"Error checking/killing process on port {port}: {e}")

import socket

class ReuseAddrHTTPServer(http.server.HTTPServer):
    allow_reuse_address = True
    address_family = socket.AF_INET

if __name__ == '__main__':
    kill_process_on_port(PORT)
    server_address = ('127.0.0.1', PORT)
    httpd = ReuseAddrHTTPServer(server_address, CustomHandler)
    print(f"Custom server running at http://localhost:{PORT}")
    httpd.serve_forever()
