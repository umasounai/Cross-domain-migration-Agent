import { LLMService } from '../core/LLMService.js';
import { JsonUtils } from '../core/JsonUtils.js';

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

    static async searchTopicContent(topic) {
        if (!topic) throw new Error('请输入要搜索的话题名称！');

        const systemPrompt = "你是一个资深的社交媒体内容研究员和资深文案。你需要针对用户提供的话题进行背景分析，并生成一篇在该话题下具有代表性的爆款文案样本。";
        const userPrompt = `目标话题：${topic}

任务：
1. 分析该话题的大致内容、舆情热度背景（用一两句话简明扼要概括，字数控制在60字以内）。
2. 为该话题拟定一个极具吸引力、高点击率的爆款文章/口播标题。
3. 撰写一篇该话题下的代表性典型爆款正文样本（字数控制在150-250字左右，结构完整，包含 Hook、论点和号召互动等元素）。

请严格以 JSON 格式输出，不要包含任何额外的对话文字或 markdown 标记。
格式要求：
{
  "overview": "话题的大致内容和热度背景...",
  "sampleTitle": "爆款标题",
  "sampleContent": "典型爆款正文样本..."
}`;

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        return JsonUtils.cleanAndParseJSON(rawRes);
    }
}
