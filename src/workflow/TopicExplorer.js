import { LLMService } from '../core/LLMService.js';
import { JsonUtils } from '../core/JsonUtils.js';
import { ConfigManager } from '../core/ConfigManager.js';

/**
 * TopicExplorer
 * Responsibilities: Generating account-tailored hot topics and searching/generating topic summaries.
 */
export class TopicExplorer {
    
    static async getHotTopicsForAccount(profile) {
        if (!profile) {
            throw new Error('请先在第一步中提取风格指纹，以获得个性化的推荐话题！');
        }

        const systemPrompt = "你是一个洞察社交媒体趋势的爆款研究专家。请根据用户的账号风格指纹，为其生成10个目前在社交平台上极具传播力、讨论度和流量热点的话题。";
        const userPrompt = `我的账号风格指纹如下：
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 受众：${profile.audience || ''}
- 内容核心：${profile.content || ''}
- 语言特色：${profile.language || ''}

请根据这些信息，生成 10 个与我账号定位高度相关、具有爆款潜力的社交媒体热点话题。
要求：
1. 话题应当具体、有针对性（例如：“千元机和旗舰机差的究竟是什么”，而不是泛泛 of “手机选购”）。
2. 请直接以 JSON 数组格式输出，不要包含任何额外的解释文字或 markdown 标记。
格式如：
[
  "话题1",
  "话题2",
  ...
]`;

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        return JsonUtils.cleanAndParseJSON(rawRes);
    }

    static async searchTopicContent(topic, seedItem = null) {
        if (!topic) throw new Error('请输入要搜索的话题名称！');

        const webBundle = await TopicExplorer.searchLiveNews(topic);
        const seededItem = TopicExplorer.seedItemToWebResult(seedItem);
        const webItems = TopicExplorer.mergeWebResults(
            seededItem ? [seededItem] : [],
            webBundle.items || []
        );
        const webContext = webItems.length
            ? webItems.map((item, i) => `${i + 1}. ${item.title}｜${item.source || '未知来源'}｜${item.snippet || ''}`).join('\n')
            : '未搜索到可靠的实时新闻结果。';

        if (ConfigManager.getActiveConfig().provider === 'mock') {
            const topTitles = webItems.slice(0, 3).map(item => `- ${item.title}`).join('\n') || '- 暂无实时结果';
            return {
                overview: `已联网检索“${topic}”。当前可参考的实时结果如下：\n${topTitles}`,
                sampleTitle: `${topic}：别只看热闹，真正值得写的是这几个切口`,
                sampleContent: `围绕“${topic}”生成内容时，不要只复述新闻本身。更好的写法是：先用一个和读者有关的场景开头，再提炼热点背后的变化，最后落到账号受众能行动的建议上。这样热点不是装饰，而是证明你的观点为什么现在值得讨论。`,
                webResults: webItems,
                hotImpact: TopicExplorer.buildHotImpact(topic, webItems)
            };
        }

        if (!webItems.length) {
            return {
                overview: `没有检索到“${topic}”的可靠实时新闻结果。当前只能把它作为账号相关话题处理，不能当作已验证热点引用。`,
                sampleTitle: `${topic}`,
                sampleContent: `这个话题更适合作为观点型选题，而不是实时新闻热点。写作时可以从目标读者的真实困惑切入，提出一个具体问题，再用账号已有经验、案例或方法论展开，避免声称“最近很火”或引用未经验证的热度背景。`,
                webResults: [],
                searchQuery: webBundle.query || topic,
                searchError: webBundle.error || '',
                hotImpact: TopicExplorer.buildHotImpact(topic, [])
            };
        }

        const systemPrompt = "你是一个资深的社交媒体内容研究员和资深文案。你需要针对用户提供的话题进行背景分析，并生成一篇在该话题下具有代表性的爆款文案样本。";
        const userPrompt = `目标话题：${topic}

【实时搜索结果】
${webContext}

任务：
1. 必须基于“实时搜索结果”分析该话题的大致内容、舆情热度背景（用一两句话简明扼要概括，字数控制在80字以内）。
2. 为该话题拟定一个极具吸引力、高点击率的爆款文章/口播标题。
3. 撰写一篇该话题下的代表性典型爆款正文样本（字数控制在150-250字左右，结构完整，包含 Hook、论点和号召互动等元素）。
4. 说明这个热点后续生成文章时应该怎么起作用：作为开头钩子、背景论据、冲突来源、还是案例素材。

请严格以 JSON 格式输出，不要包含任何额外的对话文字或 markdown 标记。
格式要求：
{
  "overview": "话题的大致内容和热度背景...",
  "sampleTitle": "爆款标题",
  "sampleContent": "典型爆款正文样本...",
  "hotImpact": "热点在后续生成中的作用说明"
}`;

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        const parsed = JsonUtils.cleanAndParseJSON(rawRes);
        parsed.webResults = webItems;
        parsed.searchQuery = webBundle.query || topic;
        parsed.hotImpact = parsed.hotImpact || TopicExplorer.buildHotImpact(topic, webItems);
        return parsed;
    }

    static async searchLiveNews(topic) {
        const queries = TopicExplorer.buildSearchQueries(topic);
        let lastBundle = null;
        for (const query of queries) {
            const bundle = await TopicExplorer.fetchLiveNews(query);
            lastBundle = bundle;
            if ((bundle.items || []).length) return bundle;
        }
        return lastBundle || { query: topic, source: 'search_failed', items: [], error: '没有可用检索词' };
    }

    static seedItemToWebResult(item) {
        if (!item || typeof item !== 'object' || !item.title) return null;
        return {
            title: item.title,
            url: item.url || '',
            source: item.platformName || item.source || '已选热点',
            publishedAt: item.publishedAt || '',
            snippet: item.snippet || item.reason || item.usageSuggestion || '',
        };
    }

    static mergeWebResults(...groups) {
        const results = [];
        const seen = new Set();
        groups.flat().forEach((item) => {
            const title = (item?.title || '').trim();
            if (!title || seen.has(title)) return;
            seen.add(title);
            results.push(item);
        });
        return results;
    }

    static async fetchLiveNews(query) {
        try {
            const res = await fetch('/api/search-topic-news', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    query,
                    limit: 6,
                    config: ConfigManager.getActiveConfig()
                })
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.message || '联网搜索失败');
            return data;
        } catch (e) {
            return {
                query,
                source: 'search_failed',
                items: [],
                error: e.message
            };
        }
    }

    static buildSearchQueries(topic) {
        const clean = (topic || '').replace(/[：:？?！!，,。.、“”"']/g, ' ').replace(/\s+/g, ' ').trim();
        const stopWords = ['是否', '会', '为什么', '怎么', '如何', '阻碍', '影响', '分析', '心理', '理性'];
        const terms = clean
            .split(/\s+/)
            .flatMap(part => part.split(/[的与和及或]/))
            .map(part => stopWords.reduce((text, word) => text.replaceAll(word, ''), part).trim())
            .filter(part => part.length >= 2 && part.length <= 8);
        const broad = terms.length ? terms.slice(0, 3).join(' ') : clean.slice(0, 16);
        return [...new Set([topic, broad, terms[0]].filter(Boolean))];
    }

    static buildHotImpact(topic, webItems) {
        if (!webItems || !webItems.length) {
            return `未找到“${topic}”的实时搜索结果，后续生成时只把它作为普通话题，不强行引用热点。`;
        }
        return `后续生成应把“${topic}”作为现实背景和开头钩子，优先引用搜索到的标题趋势，再落回账号受众的具体痛点。`;
    }
}
