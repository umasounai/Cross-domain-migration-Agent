import urllib.request
import urllib.parse
import urllib.error
import time
import datetime
import re
import html
import random
import json
import ssl
from bs4 import BeautifulSoup

try:
    ssl._create_default_https_context = ssl._create_unverified_context
except AttributeError:
    pass

def _guess_content_format(text):
    if not text:
        return "口播"
    text_len = len(text)
    
    # 1. 问答 (Q&A)
    qa_patterns = [
        r'[Q|q]\s*[:：]',
        r'[A|a]\s*[:：]',
        r'问\s*[:：]',
        r'答\s*[:：]',
        r'为什么[^？\n]+？',
        r'如何[^？\n]+？'
    ]
    qa_score = sum(1 for p in qa_patterns if re.search(p, text))
    
    # 2. 清单 (List/Checklist)
    list_patterns = [
        r'\d+[\.、]\s*\w+',
        r'第一[，、]',
        r'第二[，、]',
        r'第三[，、]',
        r'首先[，、]',
        r'其次[，、]',
        r'最后[，、]',
        r'-\s+\w+',
        r'【\d+】'
    ]
    list_score = sum(1 for p in list_patterns if re.search(p, text))
    
    # 3. 剧情 (Narrative)
    dialogue_patterns = [
        r'“[^”]{3,100}”',
        r'\w+说[：:]',
        r'[：:]\s*“'
    ]
    dialogue_score = sum(1 for p in dialogue_patterns if re.search(p, text))
    
    # 4. 图文 (Image-Text with Emojis)
    emoji_count = len(re.findall(r'[\U00010000-\U0010ffff]', text))
    
    if qa_score >= 2:
        return "问答"
    elif list_score >= 3:
        return "清单"
    elif dialogue_score >= 3:
        return "剧情"
    elif text_len < 600 and emoji_count > 10:
        return "图文"
    else:
        return "口播"

def _scrape_wechat_article(url):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            page_bytes = response.read()
            content = page_bytes.decode('utf-8', errors='ignore')
            
            soup = BeautifulSoup(content, 'html.parser')
            
            # Title extraction
            title = ""
            title_meta = soup.find("meta", property="og:title")
            if title_meta:
                title = title_meta.get("content", "")
            if not title:
                title_h1 = soup.find("h1", class_="rich_media_title")
                if title_h1:
                    title = title_h1.get_text().strip()
            title = html.unescape(title) if title else ""
            
            # Nickname extraction
            nickname = ""
            nick_match = re.search(r"nick_name\s*:\s*'([^']+)'", content)
            if nick_match:
                nickname = html.unescape(nick_match.group(1))
            else:
                nick_match_dq = re.search(r'nick_name\s*:\s*"([^"]+)"', content)
                if nick_match_dq:
                    nickname = html.unescape(nick_match_dq.group(1))
                else:
                    nickname_tag = soup.find(class_="profile_nickname")
                    if nickname_tag:
                        nickname = nickname_tag.get_text().strip()
            nickname = html.unescape(nickname) if nickname else ""
            
            # Publish time extraction
            publish_time = "未知时间"
            ct_match = re.search(r'var\s+ct\s*=\s*"(\d+)"', content)
            if ct_match:
                ts = int(ct_match.group(1))
                publish_time = datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')
            else:
                ct_match2 = re.search(r'var\s+createTime\s*=\s*"(\d+)"', content)
                if ct_match2:
                    ts = int(ct_match2.group(1))
                    publish_time = datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')
            
            # Content extraction
            article_text = ""
            content_tag = soup.find(id="js_content")
            if content_tag:
                # Strip scripts and styles
                for t in content_tag.find_all(["script", "style"]):
                    t.decompose()
                # Get text
                content_text = content_tag.get_text('\n')
                lines = [line.strip() for line in content_text.split('\n') if line.strip()]
                article_text = '\n'.join(lines)
                
            fmt = _guess_content_format(article_text)
            
            # Biz extraction
            biz = ""
            biz_match = re.search(r'biz\s*:\s*["\']([^"\']+)["\']', content)
            if biz_match:
                biz = biz_match.group(1)
            else:
                biz_match_var = re.search(r'var\s+biz\s*=\s*["\']([^"\']+)["\']', content)
                if biz_match_var:
                    biz = biz_match_var.group(1)
            
            return {
                "title": title or "未命名文章",
                "author": nickname or "未知公众号",
                "content": article_text or "未提取到正文",
                "publish_time": publish_time,
                "likes": "N/A (微信防爬限制)",
                "comments": "N/A (微信防爬限制)",
                "favorites": "N/A (微信防爬限制)",
                "format": fmt,
                "biz": biz
            }
    except Exception as e:
        print(f"Scrape {url} error: {e}")
        return None

def _scrape_wechat_profile_with_token(profile_url):
    print(f"[爬虫] 正在解析 Token 历史文章链接...")
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    # Parse query parameters
    parsed_url = urllib.parse.urlparse(profile_url)
    query_dict = urllib.parse.parse_qs(parsed_url.query)
    
    biz = query_dict.get('__biz', [''])[0]
    uin = query_dict.get('uin', [''])[0]
    key = query_dict.get('key', [''])[0]
    pass_ticket = query_dict.get('pass_ticket', [''])[0]
    
    if not biz or not uin or not key or not pass_ticket:
        msg = "[错误] 链接中缺少必要参数 (需要 __biz, uin, key, pass_ticket)"
        print(msg)
        return {"error": msg}
        
    print(f"[爬虫] 参数解析成功. biz={biz}, uin={uin}")
    
    # Construct the JSON API request URL
    api_url = (f"https://mp.weixin.qq.com/mp/profile_ext?action=getmsg&__biz={biz}"
               f"&f=json&offset=0&count=10&is_ok=1&scene=124&uin={uin}&key={key}"
               f"&pass_ticket={pass_ticket}&wxtoken=&appmsg_token=&x5=0&f=json")
               
    req = urllib.request.Request(api_url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            res_content = response.read().decode('utf-8', errors='ignore')
            res_json = json.loads(res_content)
            
            if 'general_msg_list' not in res_json:
                err_msg = res_json.get('errmsg') or res_json.get('err_msg') or 'Token/Key 可能已过期或无效'
                ret_code = res_json.get('ret', 'unknown')
                print(f"[错误] 微信接口未返回 general_msg_list. 响应内容: {res_content}")
                return {"error": f"微信接口返回异常 (ret={ret_code}): {err_msg}。提示：会话 Key (key/pass_ticket) 通常在2-3小时内失效，请在手机或电脑微信中重新打开该公众号主页以刷新 Key。"}
                
            general_msg_list = json.loads(res_json['general_msg_list'])
            msg_list = general_msg_list.get('list', [])
            
            urls = []
            for item in msg_list:
                if 'app_msg_ext_info' in item:
                    ext_info = item['app_msg_ext_info']
                    content_url = ext_info.get('content_url', '')
                    if content_url:
                        clean_url = content_url.replace('#wechat_redirect', '').replace('amp;', '')
                        if clean_url not in urls:
                            urls.append(clean_url)
                    
                    multi_list = ext_info.get('multi_app_msg_item_list', [])
                    for sub_item in multi_list:
                        sub_url = sub_item.get('content_url', '')
                        if sub_url:
                            clean_sub_url = sub_url.replace('#wechat_redirect', '').replace('amp;', '')
                            if clean_sub_url not in urls:
                                urls.append(clean_sub_url)
            
            if not urls:
                print("[错误] 未能从消息列表中提取到任何文章链接。")
                return {"error": "未能从公众号历史消息列表中提取到任何文章链接。"}
                
            print(f"[爬虫] 成功提取到 {len(urls)} 篇文章链接，开始抓取正文内容...")
            
            articles = []
            author_name = ""
            for idx, u in enumerate(urls[:10]):
                if idx > 0:
                    time.sleep(random.uniform(0.5, 1.2))
                
                print(f"[爬虫] 正在下载第 {idx+1} 篇: {u[:60]}...")
                art_data = _scrape_wechat_article(u)
                if art_data:
                    articles.append(art_data)
                    if art_data["author"] and art_data["author"] != "未知公众号":
                        author_name = art_data["author"]
                        
            if not articles:
                return {"error": "抓取文章内容失败，提取到的文章详情均为空。"}
                
            combined_posts = ""
            combined_titles = []
            for idx, art in enumerate(articles):
                combined_titles.append(art["title"])
                combined_posts += f"【推文样本{idx+1}】\n"
                combined_posts += f"标题：{art['title']}\n"
                combined_posts += f"发布时间：{art['publish_time']}\n"
                combined_posts += f"内容形式：{art['format']}\n"
                combined_posts += f"互动数据：点赞/评论/收藏均为 {art['likes']}\n"
                combined_posts += f"正文：\n{art['content']}\n\n"
                
            profile_home_url = f"https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz={biz}&scene=124#wechat_redirect"
            
            return {
                "author": author_name or "微信公众号",
                "titles": combined_titles,
                "posts": combined_posts.strip(),
                "articles": articles,
                "profile_home_url": profile_home_url
            }
            
    except Exception as e:
        print(f"[错误] 抓取 Token 历史列表失败: {e}")
        return {"error": f"抓取 Token 历史列表失败: {str(e)}"}

def search_and_scrape_wechat(query):
    # Case 1: Token-based URL input (any URL containing the key credentials)
    if "uin=" in query and "key=" in query and "pass_ticket=" in query and ("__biz=" in query or "biz=" in query):
        result = _scrape_wechat_profile_with_token(query)
        return result

    if "profile_ext" in query:
        result = _scrape_wechat_profile_with_token(query)
        return result

    # Case 2: Direct Article URLs input
    if query.startswith("http://") or query.startswith("https://") or "http" in query:
        urls = [u.strip() for u in re.split(r'[\s,;\n]+', query) if u.strip().startswith("http")]
    # Case 3: Keyword search (Sogou Weixin)
    else:
        cookie_jar = urllib.request.HTTPCookieProcessor()
        opener = urllib.request.build_opener(cookie_jar)
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': 'https://weixin.sogou.com/'
        }
        
        try:
            home_req = urllib.request.Request("https://weixin.sogou.com/", headers=headers)
            with opener.open(home_req, timeout=5) as home_resp:
                home_resp.read()
        except Exception as home_err:
            print(f"Pre-visit homepage error: {home_err}")
        
        seen_redirects = []
        for page in [1, 2, 3]:
            search_url = f"https://weixin.sogou.com/weixin?type=2&query={urllib.parse.quote(query)}&page={page}"
            req_search = urllib.request.Request(search_url, headers=headers)
            try:
                if page > 1:
                    time.sleep(random.uniform(0.5, 1.5))
                    
                with opener.open(req_search, timeout=10) as search_resp:
                    search_html = search_resp.read().decode('utf-8', errors='ignore')
                    raw_redirects = re.findall(r'href="(/link\?[^"]+)"', search_html)
                    for rel in raw_redirects:
                        if "/link?url=" in rel:
                            full_rel = "https://weixin.sogou.com" + html.unescape(rel)
                            if full_rel not in seen_redirects:
                                seen_redirects.append(full_rel)
            except Exception as search_err:
                print(f"Search query {query} page {page} error: {search_err}")
        
        urls = []
        for redirect_link in seen_redirects[:20]:
            time.sleep(random.uniform(0.3, 0.8))
            
            headers_redirect = headers.copy()
            headers_redirect['Referer'] = f"https://weixin.sogou.com/weixin?type=2&query={urllib.parse.quote(query)}"
            req_redirect = urllib.request.Request(redirect_link, headers=headers_redirect)
            try:
                with opener.open(req_redirect, timeout=8) as redirect_resp:
                    redirect_content = redirect_resp.read().decode('utf-8', errors='ignore')
                    if "location.replace" in redirect_content:
                        url_parts = re.findall(r"url\s*\+=\s*'([^']+)'", redirect_content)
                        actual_url = "".join(url_parts).replace("@", "")
                        if actual_url and "mp.weixin.qq.com" in actual_url:
                            if actual_url not in urls:
                                urls.append(actual_url)
            except Exception as redir_err:
                print(f"Resolve redirect {redirect_link} error: {redir_err}")
            
    if not urls:
        return None
        
    articles = []
    author_name = ""
    for idx, u in enumerate(urls[:20]):
        if idx > 0:
            time.sleep(random.uniform(0.3, 0.8))
            
        art_data = _scrape_wechat_article(u)
        if art_data:
            articles.append(art_data)
            if art_data["author"] and art_data["author"] != "未知公众号":
                author_name = art_data["author"]
                
    if not articles:
        return None
        
    combined_posts = ""
    combined_titles = []
    for idx, art in enumerate(articles):
        combined_titles.append(art["title"])
        combined_posts += f"【推文样本{idx+1}】\n"
        combined_posts += f"标题：{art['title']}\n"
        combined_posts += f"发布时间：{art['publish_time']}\n"
        combined_posts += f"内容形式：{art['format']}\n"
        combined_posts += f"互动数据：点赞/评论/收藏均为 {art['likes']}\n"
        combined_posts += f"正文：\n{art['content']}\n\n"
        
    # Construct profile home URL if biz was found
    profile_home_url = ""
    for art in articles:
        if art.get("biz"):
            profile_home_url = f"https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz={art['biz']}&scene=124#wechat_redirect"
            break
            
    return {
        "author": author_name or query,
        "titles": combined_titles,
        "posts": combined_posts.strip(),
        "articles": articles,
        "profile_home_url": profile_home_url
    }
