import { LLMService } from '../core/LLMService.js';
import { ConfigManager } from '../core/ConfigManager.js';

// Private helper to extract JSON from raw text
const _cleanAndParseJSON = (rawText) => {
    let clean = rawText.trim();
    if (clean.includes('```json')) {
        clean = clean.split('```json')[1].split('```')[0].trim();
    } else if (clean.includes('```')) {
        clean = clean.split('```')[1].split('```')[0].trim();
    }
    return JSON.parse(clean);
};

// Private states
let _accountStyleProfile = null;
let _viralSkeleton = null;

/**
 * ContentWorkflowEngine
 * 职责范围: 核心业务逻辑层。负责协调生成流程（提取风格 -> 生成大纲 -> 生成初稿 -> 自我批判 -> 最终润色）。
 * 明确不做什么: 不直接操作 DOM，不管理 UI 状态，不绑定事件。
 */
export class ContentWorkflowEngine {
    
    // --- Getters for current workflow state ---
    get accountStyleProfile() { return _accountStyleProfile; }
    get viralSkeleton() { return _viralSkeleton; }

    async _tryBackendExtractStyle(systemPrompt, userPrompt, metadata) {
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

    setAccountStyleProfile(profile) {
        _accountStyleProfile = profile;
    }

    setViralSkeleton(skeleton) {
        _viralSkeleton = skeleton;
    }

    async extractStyle(niche, posts) {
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
            _accountStyleProfile = backendProfile.profile;
            _accountStyleProfile.id = backendProfile.id;
            _accountStyleProfile.name = backendProfile.name;
            _accountStyleProfile.filename = backendProfile.filename;
            _accountStyleProfile.alreadySavedOnServer = true;
            return _accountStyleProfile;
        }

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        _accountStyleProfile = _cleanAndParseJSON(rawRes);
        return _accountStyleProfile;
    }

    async extractStyleFromSearch(accountName) {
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
            _accountStyleProfile = backendProfile.profile;
            _accountStyleProfile.id = backendProfile.id;
            _accountStyleProfile.name = backendProfile.name;
            _accountStyleProfile.filename = backendProfile.filename;
            _accountStyleProfile.alreadySavedOnServer = true;
            return _accountStyleProfile;
        }

        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        _accountStyleProfile = _cleanAndParseJSON(rawRes);
        return _accountStyleProfile;
    }

    async decomposeViralSkeleton(title, content) {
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
        const rawRes = await LLMService.callLLM(userPrompt, systemPrompt);
        _viralSkeleton = _cleanAndParseJSON(rawRes);
        return _viralSkeleton;
    }

    async generateInitialDraft(topic, toneOverride = 'default', customInsights = '') {
        let genSystem, genPrompt;
        let insightsSection = '';
        if (customInsights && customInsights.trim()) {
            insightsSection = `\n【融入我的个性化观点/案例/素材】\n${customInsights.trim()}\n`;
        }

        const structureStr = Array.isArray(_accountStyleProfile.structure)
            ? _accountStyleProfile.structure.join(' -> ')
            : _accountStyleProfile.structure || '';

        if (_viralSkeleton) {
            genSystem = "你是一个能够将爆款文章或热门话题转化为公众号文章的创意生成 Agent。你懂得将某种爆款的「行文骨架」嵌套在用户账号的「风格指纹」和「目标主题」里，并融入用户的个性化观点，生成一篇高质量的微信公众号文章。";
            genPrompt = `基于以下配置，为我的微信公众号生成一篇风格统一的仿写转化文案：
【我的人设风格指纹（10个核心维度）】
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning || ''}
- 人设：${_accountStyleProfile.persona || ''}
- 受众：${_accountStyleProfile.audience || ''}
- 内容核心：${_accountStyleProfile.content || ''}
- 语言特色：${_accountStyleProfile.language || ''}
- 视觉排版：${_accountStyleProfile.visual || ''}
- 情绪价值：${_accountStyleProfile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${_accountStyleProfile.interaction || ''}
- 变现转化：${_accountStyleProfile.conversion || ''}

【我需要嵌套的爆款骨架】
- Hook：${_viralSkeleton.hook}
- 情绪变化节奏：${_viralSkeleton.emotion}
- 行文步骤：
${_viralSkeleton.structure.map((s, i) => `${i+1}. ${s}`).join('\n')}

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

直接输出初稿正文，不要有任何多余的对话或解释文字。`;
        } else {
            genSystem = "你是一个能够根据热点话题和用户账号风格指纹创作微信公众号文章的创意生成 Agent。你懂得在保持用户账号的「风格指纹」和「人设特色」的同时，创作高质量的原创内容。";
            genPrompt = `基于以下配置，为我的微信公众号生成一篇风格统一的原创文案：
【我的人设风格指纹（10个核心维度）】
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning || ''}
- 人设：${_accountStyleProfile.persona || ''}
- 受众：${_accountStyleProfile.audience || ''}
- 内容核心：${_accountStyleProfile.content || ''}
- 语言特色：${_accountStyleProfile.language || ''}
- 视觉排版：${_accountStyleProfile.visual || ''}
- 情绪价值：${_accountStyleProfile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${_accountStyleProfile.interaction || ''}
- 变现转化：${_accountStyleProfile.conversion || ''}

【我的目标主题/话题】
- 话题：${topic}
- 语气修正微调：${toneOverride === 'default' ? '完全保持我的人设与语言特色' : toneOverride}
${insightsSection}

撰写要求：
1. 必须是一篇适合发布在微信公众号平台上的文章，字数适中，结构清晰。
2. 严格遵循我的人设【语言特色】、【常用结构】、【读者互动】和【情绪价值】。
3. 必须体现我的【视觉排版】特点（如：段落短小、段落留白排版、粗体高亮或表情符号的使用特点等）。
4. 如果提供了个性化观点/案例，请将其作为核心素材自然地融入到文章中。

直接输出初稿正文，不要有任何多余的对话或解释文字。`;
        }

        return await LLMService.callLLM(genPrompt, genSystem);
    }

    async runSelfCritique(draftContent) {
        let reflectionSystem, reflectionPrompt;

        const structureStr = Array.isArray(_accountStyleProfile.structure)
            ? _accountStyleProfile.structure.join(' -> ')
            : _accountStyleProfile.structure || '';

        if (_viralSkeleton) {
            reflectionSystem = "你是一个公众号内容自检反思 Agent。你的职责是评估刚刚生成的草稿是否符合「博主风格指纹」以及是否完美还原了「爆款骨架」，指出3个具体细节。";
            reflectionPrompt = `对比：
1. 博主风格（10个核心维度）：
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning || ''}
- 人设：${_accountStyleProfile.persona || ''}
- 受众：${_accountStyleProfile.audience || ''}
- 语言特色：${_accountStyleProfile.language || ''}
- 视觉排版：${_accountStyleProfile.visual || ''}
- 情绪价值：${_accountStyleProfile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${_accountStyleProfile.interaction || ''}

2. 目标骨架：Hook "${_viralSkeleton.hook}"
3. AI初稿：
"${draftContent}"

列出3条针对AI初稿在博主公众号风格还原、语言特色、微信排版规范、人设契合度以及爆款骨架嵌套方面的批判性修改意见。
请返回 JSON 格式：
{ "critiques": ["意见1", "意见2", "意见3"] }`;
        } else {
            reflectionSystem = "你是一个公众号内容自检反思 Agent。你的职责是评估刚刚生成的草稿是否符合「博主风格指纹」，指出3个具体细节。";
            reflectionPrompt = `对比：
1. 博主风格（10个核心维度）：
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning || ''}
- 人设：${_accountStyleProfile.persona || ''}
- 受众：${_accountStyleProfile.audience || ''}
- 语言特色：${_accountStyleProfile.language || ''}
- 视觉排版：${_accountStyleProfile.visual || ''}
- 情绪价值：${_accountStyleProfile.emotion || ''}
- 常用结构：${structureStr}
- 读者互动：${_accountStyleProfile.interaction || ''}

2. AI初稿：
"${draftContent}"

列出3条针对AI初稿在博主公众号风格还原、语言特色、微信排版规范以及人设契合度方面的批判性修改意见。
请返回 JSON 格式：
{ "critiques": ["意见1", "意见2", "意见3"] }`;
        }

        const reflectionRes = await LLMService.callLLM(reflectionPrompt, reflectionSystem);
        const reflectionData = _cleanAndParseJSON(reflectionRes);
        return reflectionData.critiques || [];
    }

    async polishDraft(draftContent, critiques, topic) {
        const polishSystem = "你是一个精细化的公众号文案抛光师。你将融合修改意见，输出最终无瑕疵、高传播力且最贴近博主风格的公众号文章。并在文末添加合规标识。";
        const polishPrompt = `原人设风格：
- 人设：${_accountStyleProfile.persona}
- 语言特色：${_accountStyleProfile.language}
- 视觉排版：${_accountStyleProfile.visual}
- 情绪价值：${_accountStyleProfile.emotion}
- 读者互动：${_accountStyleProfile.interaction}

目标话题：${topic}

参考以下三条修改意见重写初稿，优化微信公众号的排版格式（如合理的空行、金句突出等）：
${critiques.map((c, i) => `${i+1}. ${c}`).join('\n')}

原初稿内容：
" ${draftContent} "

输出要求：
1. 解决上述毛病，精修字句，确保文笔高度符合原人设的语言特色、视觉排版（段落留白、高亮或标点符号）以及互动套路。
2. 严格添加一行小字标识“（本文部分行文结构经由 AI 辅助创作生成，仅作分享）”。`;
        return await LLMService.callLLM(polishPrompt, polishSystem);
    }

    async refineDraft(draftContent, userPrompt, topic) {
        const refineSystem = "你是一个精细化的公众号文案优化师。你将根据用户的微调指令，对现有的公众号文章草稿进行针对性的修改和润色，同时依然保持博主的特定风格与微信公众号的排版规范。";
        const refinePrompt = `【原人设风格指纹】
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning || ''}
- 人设：${_accountStyleProfile.persona || ''}
- 语言特色：${_accountStyleProfile.language || ''}
- 视觉排版：${_accountStyleProfile.visual || ''}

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

    async getHotTopicsForAccount() {
        if (!_accountStyleProfile) {
            throw new Error('请先在第一步中提取风格指纹，以获得个性化的推荐话题！');
        }

        const systemPrompt = "你是一个洞察社交媒体趋势的爆款研究专家。请根据用户的账号风格指纹，为其生成10个目前在社交平台上极具传播力、讨论度和流量热点的话题。";
        const userPrompt = `我的账号风格指纹如下：
- 定位：${_accountStyleProfile.positioning || _accountStyleProfile.account_positioning}
- 人设：${_accountStyleProfile.persona}
- 受众：${_accountStyleProfile.audience}
- 内容核心：${_accountStyleProfile.content || ''}
- 语言特色：${_accountStyleProfile.language || ''}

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
        return _cleanAndParseJSON(rawRes);
    }

    async searchTopicContent(topic) {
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
        return _cleanAndParseJSON(rawRes);
    }
}
