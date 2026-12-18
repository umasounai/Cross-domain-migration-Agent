import { StyleExtractor } from './StyleExtractor.js';
import { ViralAnalyzer } from './ViralAnalyzer.js';
import { TopicExplorer } from './TopicExplorer.js';
import { ContentGenerator } from './ContentGenerator.js';
import { SkillAService } from './SkillAService.js';
import { AgentClient } from '../core/AgentClient.js';

// Private states
let _accountStyleProfile = null;
let _viralSkeleton = null;

/**
 * ContentWorkflowEngine
 * 职责范围: 核心业务逻辑的协调层（Orchestrator）。
 * 明确不做什么: 不直接运行具体的 LLM Prompt 或者分析细节，而是将它们委托给对应的单一职责子模块。
 */
export class ContentWorkflowEngine {
    constructor() { this.agent = new AgentClient(); }
    
    // --- Getters and Setters for current workflow state ---
    get accountStyleProfile() { return _accountStyleProfile; }
    get viralSkeleton() { return _viralSkeleton; }

    setAccountStyleProfile(profile) {
        if ((_accountStyleProfile?.accountId || _accountStyleProfile?.id) !== (profile?.accountId || profile?.id)) {
            this.agent.taskId = null;
            this.agent.accountId = profile?.accountId || profile?.id || null;
        }
        _accountStyleProfile = profile;
        window.dispatchEvent(new CustomEvent('agent-account', { detail: profile }));
    }

    setViralSkeleton(skeleton) {
        _viralSkeleton = skeleton;
    }

    async extractStyle(niche, posts) {
        this.setAccountStyleProfile(await StyleExtractor.extractStyle(niche, posts));
        return _accountStyleProfile;
    }

    async extractStyleFromSearch(accountName) {
        this.setAccountStyleProfile(await StyleExtractor.extractStyleFromSearch(accountName));
        return _accountStyleProfile;
    }

    async decomposeViralSkeleton(title, content) {
        _viralSkeleton = await ViralAnalyzer.decomposeViralSkeleton(title, content);
        return _viralSkeleton;
    }

    async runSkillA(payload) {
        const result = await SkillAService.run(payload);
        if (result.profileForWorkflow) {
            this.setAccountStyleProfile(result.profileForWorkflow);
        }
        if (result.skeletonForWorkflow) {
            _viralSkeleton = result.skeletonForWorkflow;
        }
        return result;
    }

    async getHotTopicsForAccount() {
        return await TopicExplorer.getHotTopicsForAccount(this.accountStyleProfile);
    }

    async searchTopicContent(topic, seedItem = null) {
        return await TopicExplorer.searchTopicContent(topic, seedItem);
    }

    async generateInitialDraft(topic, toneOverride = 'default', customInsights = '') {
        return await ContentGenerator.generateInitialDraft(
            this.agent,
            this.accountStyleProfile, 
            this.viralSkeleton, 
            topic, 
            toneOverride, 
            customInsights
        );
    }

    async runSelfCritique(draftContent) {
        return await ContentGenerator.runSelfCritique(
            this.agent,
            draftContent
        );
    }

    async polishDraft(draftContent, critiques, topic) {
        return await ContentGenerator.polishDraft(
            this.agent,
            draftContent, 
            critiques, 
            topic
        );
    }

    async refineDraft(draftContent, userPrompt, topic, options = {}) {
        return await ContentGenerator.refineDraft(
            this.agent,
            draftContent, 
            userPrompt, 
            options
        );
    }
}
