import { LLMService } from '../core/LLMService.js';
import { JsonUtils } from '../core/JsonUtils.js';
import { ConfigManager } from '../core/ConfigManager.js';
import { TopicExplorer } from './TopicExplorer.js';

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

        // —— 联网取证（grounding），减少事实幻觉 ——
        const provider = ConfigManager.getActiveConfig().provider;
        const nativeSearch = LLMService.supportsNativeWebSearch(provider);
        let groundingSection = '';
        if (!nativeSearch && topic) {
            // 原生不支持联网的厂商：先走后端搜索，把真实资料注入 prompt
            try {
                const bundle = await TopicExplorer.searchLiveNews(topic);
                const items = bundle.items || [];
                if (items.length) {
                    groundingSection = `\n【联网检索到的事实参考（具体数据/型号/名称只能从这里取）】\n`
                        + items.map((it, i) => `${i + 1}. ${it.title}｜${it.source || ''}｜${it.snippet || ''}`).join('\n')
                        + '\n';
                }
            } catch (e) { /* 搜索失败则仅靠下方硬约束兜底 */ }
        }

        const factRule = nativeSearch
            ? '需要任何具体事实（价格、配置参数、销量、时间、统计数字、人名、车型/产品型号等）时，必须先用联网搜索查证，并确保与检索到的真实信息一致。'
            : '需要任何具体事实（价格、配置参数、销量、时间、统计数字、人名、车型/产品型号等）时，只能引用上面【联网检索到的事实参考】里的内容；其中没有的，一律不要写。';
        const hardeningBlock = `【事实准确性铁律（最高优先级，必须遵守）】
1. 严禁编造具体事实。${factRule}
2. 没有可靠依据的具体数字宁可不写：改用定性描述（如"价格相近""差距不大"）或邀请读者补充，绝不杜撰。
3. 爆款骨架/原帖只提供"选题方向与行文框架"，禁止照搬其中出现的具体品牌、产品、车型或案例（例如原帖里的某款车）；请围绕"我的目标话题"自行选取真实、贴切的对象。
4. 若话题涉及对比/选购，请基于真实信息选取恰当的对比对象（如价格相近的不同品牌/国产与进口产品），不要沿用原帖里的具体例子。`;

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
${insightsSection}${groundingSection}
${hardeningBlock}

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
${insightsSection}${groundingSection}
${hardeningBlock}


撰写要求：
1. 必须是一篇适合发布在微信公众号平台上的文章，字数适中，结构清晰。
2. 严格遵循我的人设【语言特色】、【常用结构】、【读者互动】和【情绪价值】。
3. 必须体现我的【视觉排版】特点（如：段落短小、段落留白排版、粗体高亮或表情符号的使用特点等）。
4. 如果提供了个性化观点/案例，请将其作为核心素材自然地融入到文章中。
5. 如果个性化素材中包含【选中热点】【热点作用】【实时背景】【搜索来源】，必须让热点在正文中发挥明确作用：可以作为开头钩子、现实背景、冲突来源或案例论据，但不要生硬堆新闻标题。

直接输出初稿正文，不要有任何多余的对话或解释文字。`;
        }

        try {
            return await LLMService.callLLM(genPrompt, genSystem, { webSearch: nativeSearch });
        } catch (e) {
            // 原生联网工具可能未开通/被拒：回退为普通生成（仍受事实铁律约束）
            if (nativeSearch) {
                console.warn('原生联网搜索调用失败，回退为不联网生成:', e.message);
                return await LLMService.callLLM(genPrompt, genSystem, { webSearch: false });
            }
            throw e;
        }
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
特别检查：初稿是否出现了无可靠依据的具体数字/事实（价格、配置参数、销量、型号、日期等），或直接照搬了原帖/骨架里的具体案例（如某款车）；若有，其中一条意见必须明确指出并要求改为定性表述、留白或删除。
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
特别检查：初稿是否出现了无可靠依据的具体数字/事实（价格、配置参数、销量、型号、日期等），或直接照搬了原帖/骨架里的具体案例（如某款车）；若有，其中一条意见必须明确指出并要求改为定性表述、留白或删除。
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
2. 不要新增任何无依据的具体数字/事实；对没有把握的具体数据（价格、参数、销量、型号等）改为定性表述或删除，绝不杜撰。
3. 严格添加一行小字标识“（本文部分行文结构经由 AI 辅助创作生成，仅作分享）”。`;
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
