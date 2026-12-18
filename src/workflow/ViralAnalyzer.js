import { LLMService } from '../core/LLMService.js';
import { JsonUtils } from '../core/JsonUtils.js';

/**
 * ViralAnalyzer
 * Responsibilities: Step 2 viral skeleton extraction and deconstruction from user-provided post content.
 */
export class ViralAnalyzer {
    
    static async decomposeViralSkeleton(title, content) {
        if (!title || !content) throw new Error('请输入爆款的标题和内容！');

        const systemPrompt = "你是一个专门解构爆款流控机制和文案逻辑的内容黑客。你的任务是剥离爆款文章中的行业和名词细节，将其提炼为可复用的「结构骨架」(Viral Skeleton)。请严格以规定的JSON结构输出。";
        const userPrompt = `解构爆款：
标题：${title}
正文：
${content}
 
提炼要求：
1. hook: 钩子机制
2. emotion: 情绪波动
3. structure: 行文的黄金段落脉络数组
4. driver: 收藏/转发底层驱动逻辑
 
请返回严格JSON：
{
  "hook": "...",
  "emotion": "...",
  "structure": ["步骤1", "步骤2", "步骤3"],
  "driver": "..."
}`;
        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt, { stage: 'analyze' });
        const result = JsonUtils.cleanAndParseJSON(rawRes);
        if (!Array.isArray(result.structure)) throw new Error('骨架结构格式无效，请重试');
        return { ...result, title, topic: result.topic || title };
    }
}
