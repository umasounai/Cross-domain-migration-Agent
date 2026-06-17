import { LLMService } from '../core/LLMService.js';
import { JsonUtils } from '../core/JsonUtils.js';

/**
 * ContentGenerator
 * Responsibilities: Step 3 content creation, self-reflection/critique loops, polishing, and interactive refining.
 */
export class ContentGenerator {
    
    static async generateInitialDraft(profile, skeleton, topic, toneOverride = 'default', customInsights = '') {
        if (!profile) throw new Error('请提供本账号风格指纹以进行转换生成！');

        let genSystem, genPrompt;
        let insightsSection = '';
        if (customInsights && customInsights.trim()) {
            insightsSection = `\n【融入我的个性化观点/案例/素材】\n${customInsights.trim()}\n`;
        }

        const structureStr = Array.isArray(profile.structure)
            ? profile.structure.join(' -> ')
            : profile.structure || '';

        if (skeleton) {
            genSystem = "你是一个能够将爆款文章或热门话题转化为公众号文章的创意生成 Agent。你懂得将某种爆款的「行文骨架」嵌套在用户账号的「风格指纹」和「目标主题」里，并融入用户的个性化观点，生成一篇高质量的微信公众号文章。";
            genPrompt = `基于以下配置，为我的微信公众号生成一篇风格统一的仿写转化文案：
【我的人设风格指纹（10个核心维度）】
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 受众：${profile.audience || ''}
- 内容核心：${profile.content || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}
- 情绪价值：${profile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${profile.interaction || ''}
- 变现转化：${profile.conversion || ''}

【我需要嵌套的爆款骨架】
- Hook：${skeleton.hook}
- 情绪变化节奏：${skeleton.emotion}
- 行文步骤：
${skeleton.structure.map((s, i) => `${i+1}. ${s}`).join('\n')}

【我的目标主题/话题】
- 新话题：${topic}
- 语气修正微调：${toneOverride === 'default' ? '完全保持我的人设与语言特色' : toneOverride}
${insightsSection}
撰写要求：
1. 必须是一篇适合发布在微信公众号平台上的文章，字数适中，结构清晰。
2. 严格遵循我的人设【语言特色】、【常用结构】、【读者互动】和【情绪价值】。
3. 必须体现我的【视觉排版】特点（如：段落短小、段落留白排版、粗体高亮或表情符号的使用特点等）。
4. 完美融合爆款骨架 of 行文节奏和情绪起伏。
5. 如果提供了个性化观点/案例，请将其作为核心素材自然地融入到文章中。
6. 如果个性化素材中包含【选中热点】【热点作用】【实时背景】【搜索来源】，必须让热点在正文中发挥明确作用：可以作为开头钩子、现实背景、冲突来源或案例论据，但不要生硬堆新闻标题。

直接输出初稿正文，不要有任何多余的对话或解释文字。`;
        } else {
            genSystem = "你是一个能够根据热点话题和用户账号风格指纹创作微信公众号文章的创意生成 Agent。你懂得在保持用户账号的「风格指纹」和「人设特色」的同时，创作高质量的原创内容。";
            genPrompt = `基于以下配置，为我的微信公众号生成一篇风格统一的原创文案：
【我的人设风格指纹（10个核心维度）】
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 受众：${profile.audience || ''}
- 内容核心：${profile.content || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}
- 情绪价值：${profile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${profile.interaction || ''}
- 变现转化：${profile.conversion || ''}

【我的目标主题/话题】
- 话题：${topic}
- 语气修正微调：${toneOverride === 'default' ? '完全保持我的人设与语言特色' : toneOverride}
${insightsSection}

撰写要求：
1. 必须是一篇适合发布在微信公众号平台上的文章，字数适中，结构清晰。
2. 严格遵循我的人设【语言特色】、【常用结构】、【读者互动】和【情绪价值】。
3. 必须体现我的【视觉排版】特点（如：段落短小、段落留白排版、粗体高亮或表情符号的使用特点等）。
4. 如果提供了个性化观点/案例，请将其作为核心素材自然地融入到文章中。
5. 如果个性化素材中包含【选中热点】【热点作用】【实时背景】【搜索来源】，必须让热点在正文中发挥明确作用：可以作为开头钩子、现实背景、冲突来源或案例论据，但不要生硬堆新闻标题。

直接输出初稿正文，不要有任何多余的对话或解释文字。`;
        }

        return await LLMService.callLLM(genPrompt, genSystem);
    }

    static async runSelfCritique(profile, skeleton, draftContent) {
        if (!profile) throw new Error('请提供本账号风格指纹以进行自检反思！');

        let reflectionSystem, reflectionPrompt;
        const structureStr = Array.isArray(profile.structure)
            ? profile.structure.join(' -> ')
            : profile.structure || '';

        if (skeleton) {
            reflectionSystem = "你是一个公众号内容自检反思 Agent。你的职责是评估刚刚生成的草稿是否符合「博主风格指纹」以及是否完美还原了「爆款骨架」，指出3个具体细节。";
            reflectionPrompt = `对比：
1. 博主风格（10个核心维度）：
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 受众：${profile.audience || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}
- 情绪价值：${profile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${profile.interaction || ''}

2. 目标骨架：Hook "${skeleton.hook}"
3. AI初稿：
"${draftContent}"

列出3条针对AI初稿在博主公众号风格还原、语言特色、微信排版规范、人设契合度以及爆款骨架嵌套方面的批判性修改意见。
请返回 JSON 格式：
{ "critiques": ["意见1", "意见2", "意见3"] }`;
        } else {
            reflectionSystem = "你是一个公众号内容自检反思 Agent。你的职责是评估刚刚生成的草稿是否符合「博主风格指纹」，指出3个具体细节。";
            reflectionPrompt = `对比：
1. 博主风格（10个核心维度）：
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 受众：${profile.audience || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}
- 情绪价值：${profile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${profile.interaction || ''}

2. AI初稿：
"${draftContent}"

列出3条针对AI初稿在博主公众号风格还原、语言特色、微信排版规范以及人设契合度方面的批判性修改意见。
请返回 JSON 格式：
{ "critiques": ["意见1", "意见2", "意见3"] }`;
        }

        const reflectionRes = await LLMService.callLLM(reflectionPrompt, reflectionSystem);
        const reflectionData = JsonUtils.cleanAndParseJSON(reflectionRes);
        return reflectionData.critiques || [];
    }

    static async polishDraft(profile, draftContent, critiques, topic) {
        if (!profile) throw new Error('请提供本账号风格指纹以进行文案抛光！');

        const polishSystem = "你是一个精细化的公众号文案抛光师。你将融合修改意见，输出最终无瑕疵、高传播力且最贴近博主风格的公众号文章。并在文末添加合规标识。";
        const polishPrompt = `原人设风格：
- 人设：${profile.persona || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}
- 情绪价值：${profile.emotion || ''}
- 读者互动：${profile.interaction || ''}

目标话题：${topic}

参考以下三条修改意见重写初稿，优化微信公众号的排版格式（如合理的空行、金句突出等）：
${critiques.map((c, i) => `${i+1}. ${c}`).join('\n')}

原初稿内容：
"${draftContent}"

输出要求：
1. 解决上述毛病，精修字句，确保文笔高度符合原人设的语言特色、视觉排版（段落留白、高亮或标点符号）以及互动套路。
2. 严格添加一行小字标识“（本文部分行文结构经由 AI 辅助创作生成，仅作分享）”。`;
        return await LLMService.callLLM(polishPrompt, polishSystem);
    }

    static async refineDraft(profile, draftContent, userPrompt, topic) {
        if (!profile) throw new Error('请提供本账号风格指纹以进行微调！');

        const refineSystem = "你是一个精细化的公众号文案优化师。你将根据用户的微调指令，对现有的公众号文章草稿进行针对性的修改和润色，同时依然保持博主的特定风格与微信公众号的排版规范。";
        const refinePrompt = `【原人设风格指纹】
- 定位：${profile.positioning || profile.account_positioning || ''}
- 人设：${profile.persona || ''}
- 语言特色：${profile.language || ''}
- 视觉排版：${profile.visual || ''}

【目标话题】
${topic}

【当前文章草稿】
"""
${draftContent}
"""

【用户的微调指令】
👉 ${userPrompt}

【修改要求】
1. 严格根据用户的微调指令修改当前文章草稿，只修改指令提及的部分，保持其余部分的风格和内容。
2. 确保排版整洁、段落留白合理，符合原人设风格。
3. 必须在文末保留这一行小字标识：“（本文部分行文结构经由 AI 辅助创作生成，仅作分享）”。

直接输出修改后的完整正文，不要有任何多余的对话或解释文字。`;

        return await LLMService.callLLM(refinePrompt, refineSystem);
    }
}
