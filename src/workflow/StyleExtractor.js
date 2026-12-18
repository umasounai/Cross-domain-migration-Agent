import { AgentClient } from '../core/AgentClient.js';
import { ConfigManager } from '../core/ConfigManager.js';

const STYLE_SYSTEM = '根据真实账号样本提取十维风格指纹。仅输出 JSON，字段为 positioning、persona、audience、content、language、visual、emotion、structure（字符串数组）、interaction、conversion。不足以判断的字段标为未知，保留样本中的排版和 Emoji 特征。';

export class StyleExtractor {
    static async analyze(metadata) {
        const response = await fetch('/api/extract-style', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ config: ConfigManager.getActiveConfig(), metadata,
                systemPrompt: STYLE_SYSTEM, userPrompt: `账号定位：${metadata.niche || metadata.searchName}\n真实样本：\n${metadata.posts}` })
        });
        const report = await response.json();
        if (!response.ok) throw new Error(report.message || '风格分析失败');
        return { ...report.profile, id: report.id, accountId: report.accountId || report.id,
            name: report.name, filename: report.filename, platform: report.platform,
            articles: report.articles || [], alreadySavedOnServer: true };
    }

    static async extractStyle(niche, posts) {
        if (!niche || !posts) throw new Error('请输入账号领域并提供真实代表帖子');
        return StyleExtractor.analyze({ mode: 'manual', niche, posts, platform: document.getElementById('acc-platform')?.value || 'manual' });
    }

    static async extractStyleFromSearch(query) {
        const platform = document.getElementById('acc-platform')?.value || 'zhihu';
        const strategy = platform === 'zhihu' ? document.getElementById('collection-strategy')?.value || 'gui' : 'crawler';
        const log = (text, type = 'info') => window.addSearchLog?.(text, type);
        const accountId = `source:${platform}:${await StyleExtractor.hash(query)}`;
        const pendingKey = `xtrans_collection_${accountId}`;
        let pending = JSON.parse(localStorage.getItem(pendingKey) || 'null');
        if (pending?.strategy !== strategy) pending = null;
        let articles = pending?.articles || [];
        let queue = pending?.queue ?? null;
        const fetchTool = async (name, args) => {
            log(`正在${name === 'list_account_posts' ? '发现账号历史帖子' : '读取帖子原文'}（${strategy}）…`);
            localStorage.setItem(pendingKey, JSON.stringify({ strategy, articles, queue, operation: { name, args } }));
            const result = await AgentClient.run('tool', { name, accountId, arguments: args });
            if (['needs_human', 'exhausted', 'failed'].includes(result.status)) {
                localStorage.setItem(pendingKey, JSON.stringify({ strategy, articles, queue, operation: { name, args, session_id: result.sessionId } }));
                throw new Error(`${result.message}。完成后再次点击“提取风格指纹”可继续。`);
            }
            return result;
        };
        if (queue === null) {
            const detail = /\/answer\/|zhuanlan\.zhihu\.com\/p\/|mp\.weixin\.qq\.com\/s/.test(query);
            const name = detail ? 'fetch_post' : 'list_account_posts';
            const args = detail ? { url: query, strategy } : { platform, query, strategy, limit: 5 };
            if (pending?.operation?.session_id) args.session_id = pending.operation.session_id;
            const result = await fetchTool(name, args);
            if (!result.items?.length) throw new Error('没有采集到真实样本，请重试或手动粘贴代表帖子');
            queue = result.items.slice(0, 5);
        }
        while (queue.length) {
            const item = queue[0];
            if (item.content) articles.push(item);
            else {
                const args = { url: item.url, strategy };
                if (pending?.operation?.name === 'fetch_post' && pending.operation.args.url === item.url) args.session_id = pending.operation.session_id;
                const post = await fetchTool('fetch_post', args);
                articles.push(...(post.items || []));
            }
            queue.shift(); pending = null;
            localStorage.setItem(pendingKey, JSON.stringify({ strategy, articles, queue }));
        }
        articles = articles.filter(a => a.content?.trim());
        if (!articles.length) throw new Error('没有可用的完整正文，请手动导入真实样本');
        localStorage.removeItem(pendingKey);
        log(`已取得 ${articles.length} 篇真实样本，正在提取风格…`, 'success');
        return StyleExtractor.analyze({ mode: 'search', searchName: query, platform, accountId,
            niche: articles.find(a => a.author)?.author || '', articles,
            posts: articles.map(a => `标题：${a.title || ''}\n形式：${a.format || '未知'}\n浏览量：${a.views ?? '未取得'}\n赞同：${a.likes ?? '未取得'}\n评论：${a.comments ?? '未取得'}\n正文：\n${a.content.slice(0, 6500)}`).join('\n\n---\n\n').slice(0, 40000) });
    }

    static async hash(value) {
        const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
        return [...new Uint8Array(bytes)].map(x => x.toString(16).padStart(2, '0')).join('').slice(0, 24);
    }

    static async collectPost(url, strategy = 'auto') {
        const accountId = `reference:${await StyleExtractor.hash(url)}`;
        const key = `xtrans_reference_${accountId}`;
        const pending = JSON.parse(localStorage.getItem(key) || 'null');
        const args = { url, strategy };
        if (pending?.strategy === strategy && pending.sessionId) args.session_id = pending.sessionId;
        const result = await AgentClient.run('tool', { name: 'fetch_post', accountId, arguments: args });
        if (['needs_human', 'exhausted', 'failed'].includes(result.status)) {
            localStorage.setItem(key, JSON.stringify({ strategy, sessionId: result.sessionId }));
            throw new Error(`${result.message}。完成后再次点击“提取爆款骨架”可继续。`);
        }
        const article = result.items?.find(item => item.content?.trim());
        if (!article) throw new Error('没有取得完整的真实参考正文，请手动粘贴');
        localStorage.removeItem(key);
        return article;
    }
}
