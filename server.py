import http.server
import json
import os
import urllib.parse
import urllib.request
import urllib.error
import time
import datetime
from skill_a_service import SkillAService

PORT = 8008
DIRECTORY = "."
STORAGE_DIR = "style_extraction"

def call_llm(provider, model, key, url, prompt, system_instruction=""):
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
                self.wfile.write(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False).encode('utf-8'))
                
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

if __name__ == '__main__':
    server_address = ('', PORT)
    httpd = http.server.HTTPServer(server_address, CustomHandler)
    print(f"Custom server running at http://localhost:{PORT}")
    httpd.serve_forever()
