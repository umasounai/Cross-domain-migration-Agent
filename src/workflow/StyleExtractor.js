import { LLMService } from '../core/LLMService.js';
import { ConfigManager } from '../core/ConfigManager.js';
import { JsonUtils } from '../core/JsonUtils.js';

/**
 * StyleExtractor
 * Responsibilities: Step 1 account style analysis and extraction (both manual and search modes).
 */
export class StyleExtractor {
    
    static async _tryBackendExtractStyle(systemPrompt, userPrompt, metadata) {
        const config = ConfigManager.getActiveConfig();
        try {
            const res = await fetch('/api/extract-style', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    config: config,
                    systemPrompt: systemPrompt,
                    userPrompt: userPrompt,
                    metadata: metadata
                })
            });
            if (res.ok) {
                const profileObj = await res.json();
                return profileObj;
            } else {
                const errData = await res.json().catch(() => ({}));
                console.warn('Backend extract-style returned error status:', errData.message || 'Unknown error');
            }
        } catch (e) {
            console.warn('Backend extract-style network failed, falling back to client-side:', e);
        }
        return null;
    }

    static async extractStyle(niche, posts) {
        if (!niche || !posts) throw new Error('请输入账号领域并提供代表性帖子内容！');
        
        const systemPrompt = "你是一个深谙社交媒体营销和内容人设拆解的AI Agent。你的任务是分析用户的发帖样本，从“定位、人设、受众、内容、语言、视觉、情绪、结构、互动、转化”等十个核心维度提炼出其专属的「风格指纹」(Style Fingerprint)。请严格按照规定的JSON格式输出，不要包含任何额外的对话文字。";
        const userPrompt = `请分析以下信息：
账号领域定位：${niche}
发帖样本：
${posts}
 
提取要求（十维度分析）：
1. positioning: 定位。它是谁？探讨的核心领域或品牌定位是什么？
2. persona: 人设。它像什么样的人？博主展现出的语气形象特征是什么？
3. audience: 受众。它给谁看？核心目标群体 and 读者群画像是什么？
4. content: 内容。它讲什么？主要探讨哪些话题和主题内容？
5. language: 语言。它怎么说？常用语气、句式和修辞等话语风格是什么？
6. visual: 视觉。它怎么看起来？例如：段落留白排版、粗体高亮或表情符号的使用特点。
7. emotion: 情绪。它让人产生什么感觉？能给读者提供什么样的情绪价值？
8. structure: 结构。它有什么固定套路？列出文章通常遵循的黄金逻辑/叙事排版段落步骤（以步骤数组返回）。
9. interaction: 互动。它如何和用户建立关系？开头和结尾如何吸引、调动读者或与读者产生对话？
10. conversion: 转化。它如何变现？变现的路径与商业闭环机制是什么？
 
请返回严格的JSON：
{
  "positioning": "...",
  "persona": "...",
  "audience": "...",
  "content": "...",
  "language": "...",
  "visual": "...",
  "emotion": "...",
  "structure": ["步骤1", "步骤2", "步骤3"],
  "interaction": "...",
  "conversion": "..."
}`;

        const metadata = {
            mode: 'manual',
            niche: niche,
            posts: posts,
            platform: 'manual'
        };

        const backendProfile = await this._tryBackendExtractStyle(systemPrompt, userPrompt, metadata);
        if (backendProfile) {
            const profile = backendProfile.profile;
            profile.id = backendProfile.id;
            profile.name = backendProfile.name;
            profile.filename = backendProfile.filename;
            profile.alreadySavedOnServer = true;
            return profile;
        }

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        return JsonUtils.cleanAndParseJSON(rawRes);
    }

    static async extractStyleFromSearch(accountName) {
        const logStream = (msg, type = 'info') => {
            if (window.addSearchLog) {
                window.addSearchLog(msg, type);
            } else {
                console.log(`[${type}] ${msg}`);
            }
        };

        const platformEl0 = document.getElementById('acc-platform');
        const searchPlatform = platformEl0 ? platformEl0.value : 'wechat';
        const isZhihu = searchPlatform === 'zhihu';
        const scrapeEndpoint = isZhihu ? '/api/scrape-zhihu' : '/api/scrape-wechat';
        const crawlerLabel = isZhihu ? '知乎' : '微信公众号';

        logStream(`正在启动${crawlerLabel}爬虫，目标账号/链接: "${accountName}"...`, 'info');
        if (isZhihu) {
            logStream(`[提示] 首次抓取会弹出浏览器，请扫码登录知乎；登录态会被保存复用。`, 'info');
        }

        let scrapeResult = null;
        try {
            const res = await fetch(scrapeEndpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: accountName })
            });
            if (res.ok) {
                scrapeResult = await res.json();
            } else {
                const errData = await res.json().catch(() => ({}));
                logStream(`爬虫接口返回异常: ${errData.message || '未知错误'}`, 'error');
            }
        } catch (e) {
            logStream(`爬虫服务连接失败: ${e.message}`, 'error');
        }

        if (scrapeResult && scrapeResult.status === 'success' && scrapeResult.posts) {
            const articles = scrapeResult.articles || [];
            logStream(`成功爬取并解析 ${articles.length} 篇最新文章!`, 'success');
            
            if (scrapeResult.profile_home_url) {
                logStream(`[提示] 已自动定位该公众号主页链接:`, 'info');
                logStream(`${scrapeResult.profile_home_url}`, 'success');
                logStream(`[提示] 如需获取该公众号最新发布的全部文章，您可以：`, 'info');
                logStream(`1. 复制上方主页链接并发送至微信电脑版「文件传输助手」中打开。`, 'info');
                logStream(`2. 配合 Fiddler 抓取带有 key 和 pass_ticket 的完整 profile_ext 请求网址。`, 'info');
                logStream(`3. 将完整网址粘贴到本搜索框中，即可实现最新推文 100% 精准抓取！`, 'info');
            }
            
            const formatCounts = {};
            articles.forEach((art, i) => {
                const f = art.format || '口播';
                formatCounts[f] = (formatCounts[f] || 0) + 1;
                logStream(`- [${f}] 《${art.title}》 (发布于 ${art.publish_time})`, 'success');
            });
            
            const stats = Object.entries(formatCounts).map(([fmt, count]) => `${fmt}: ${count}篇`).join(', ');
            logStream(`[分析] 抓取样本特征分布: ${stats}。总正文字数: ${scrapeResult.posts.length} 字。`, 'info');
            logStream(`正在分析文章风格特征并提取“风格指纹”...`, 'info');

            const systemPrompt = "你是一个深谙社交媒体营销和内容人设拆解的AI Agent。你的任务是分析用户的发帖样本，从“定位、人设、受众、内容、语言、视觉、情绪、结构、互动、转化”等十个核心维度提炼出其专属的「风格指纹」(Style Fingerprint)。请严格按照规定的JSON格式输出，不要包含任何额外的对话文字。";
            const userPrompt = `请分析以下信息：
账号领域定位：${scrapeResult.author}
发帖样本：
${scrapeResult.posts}
 
提取要求（十维度分析）：
1. positioning: 定位。它是谁？探讨的核心领域或品牌定位是什么？
2. persona: 人设。它像什么样的人？博主展现出的语气形象特征是什么？
3. audience: 受众。它给谁看？核心目标群体 and 读者群画像是什么？
4. content: 内容。它讲什么？主要探讨哪些话题和主题内容？
5. language: 语言。它怎么说？常用语气、句式和修辞等话语风格是什么？
6. visual: 视觉。它怎么看起来？例如：段落留白排版、粗体高亮或表情符号的使用特点。
7. emotion: 情绪。它让人产生什么感觉？能给读者提供什么样的情绪价值？
8. structure: 结构。它有什么固定套路？列出文章通常遵循的黄金逻辑/叙事排版段落步骤（以步骤数组返回）。
9. interaction: 互动。它如何和用户建立关系？开头和结尾如何吸引、调动读者或与读者产生对话？
10. conversion: 转化。它如何变现？变现的路径与商业闭环机制是什么？
 
请返回严格的JSON：
{
  "positioning": "...",
  "persona": "...",
  "audience": "...",
  "content": "...",
  "language": "...",
  "visual": "...",
  "emotion": "...",
  "structure": ["步骤1", "步骤2", "步骤3"],
  "interaction": "...",
  "conversion": "..."
}`;

            const platformEl = document.getElementById('acc-platform');
            const platform = platformEl ? platformEl.value : 'wechat';

            const metadata = {
                mode: 'search',
                searchName: accountName,
                platform: platform,
                niche: scrapeResult.author,
                posts: scrapeResult.posts,
                articles: articles
            };

            const backendProfile = await this._tryBackendExtractStyle(systemPrompt, userPrompt, metadata);
            if (backendProfile) {
                const profile = backendProfile.profile;
                profile.id = backendProfile.id;
                profile.name = backendProfile.name;
                profile.filename = backendProfile.filename;
                profile.alreadySavedOnServer = true;
                profile.articles = backendProfile.articles || [];
                logStream(`风格提取分析完成！已存盘至服务器。`, 'success');
                return profile;
            }

            const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
            const parsed = JsonUtils.cleanAndParseJSON(rawRes);
            parsed.articles = articles;
            logStream(`风格提取分析完成！`, 'success');
            return parsed;
        }

        logStream(`[警告] 无法爬取真实推文内容，正在启动大模型“记忆拟真模式”进行云端还原提取...`, 'error');

        const systemPrompt = "你是一个微信公众号分析与自媒体内容研究专家。你需要回忆你的知识库中关于该公众号的风格，拟真生成其 2 篇典型推文片段。随后从“定位、人设、受众、内容、语言、视觉、情绪、结构、互动、转化”等十个核心维度提取其「风格指纹」。请严格按照规定的JSON格式返回。";
        const userPrompt = `定位公众号：「${accountName}」
任务：
1. 拟真回忆或构造 2 篇此公众号最典型的推文样本。
2. 提取「风格指纹」（十维度分析）。
 
必须严格 JSON 格式：
{
  "positioning": "定位：核心探讨领域与心智定位",
  "persona": "人设：博主的人设特征与语调性格",
  "audience": "受众：内容写给谁看，目标群体是谁",
  "content": "内容：核心讲什么主题内容",
  "language": "语言：话语风格与修辞语气特征",
  "visual": "视觉：排版风格、段落留白及表情符号的使用特点",
  "emotion": "情绪：让人产生什么情绪价值和感觉",
  "structure": ["典型结构步骤1", "典型结构步骤2", "典型结构步骤3"],
  "interaction": "互动：如何和用户建立关系与互动",
  "conversion": "转化：变现机制与商业路径"
}`;

        const platformEl = document.getElementById('acc-platform');
        const platform = platformEl ? platformEl.value : 'wechat';

        const metadata = {
            mode: 'search',
            searchName: accountName,
            platform: platform
        };

        const backendProfile = await this._tryBackendExtractStyle(systemPrompt, userPrompt, metadata);
        if (backendProfile) {
            const profile = backendProfile.profile;
            profile.id = backendProfile.id;
            profile.name = backendProfile.name;
            profile.filename = backendProfile.filename;
            profile.alreadySavedOnServer = true;
            logStream(`拟真风格分析完成！已存盘至服务器。`, 'success');
            return profile;
        }

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        const parsed = JsonUtils.cleanAndParseJSON(rawRes);
        logStream(`拟真风格分析完成！`, 'success');
        return parsed;
    }
}
