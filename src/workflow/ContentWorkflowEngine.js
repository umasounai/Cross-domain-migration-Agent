import { StyleExtractor } from './StyleExtractor.js';
import { ViralAnalyzer } from './ViralAnalyzer.js';
import { TopicExplorer } from './TopicExplorer.js';
import { ContentGenerator } from './ContentGenerator.js';
import { SkillAService } from './SkillAService.js';

// Private states
let _accountStyleProfile = null;
let _viralSkeleton = null;

/**
 * ContentWorkflowEngine
 * 职责范围: 核心业务逻辑的协调层（Orchestrator）。
 * 明确不做什么: 不直接运行具体的 LLM Prompt 或者分析细节，而是将它们委托给对应的单一职责子模块。
 */
export class ContentWorkflowEngine {
    
    // --- Getters and Setters for current workflow state ---
    get accountStyleProfile() { return _accountStyleProfile; }
    get viralSkeleton() { return _viralSkeleton; }

    setAccountStyleProfile(profile) {
        _accountStyleProfile = profile;
    }

    setViralSkeleton(skeleton) {
        _viralSkeleton = skeleton;
    }

    async extractStyle(niche, posts) {
        _accountStyleProfile = await StyleExtractor.extractStyle(niche, posts);
        return _accountStyleProfile;
    }

    async extractStyleFromSearch(accountName) {
        _accountStyleProfile = await StyleExtractor.extractStyleFromSearch(accountName);
        return _accountStyleProfile;
    }

    async decomposeViralSkeleton(title, content) {
        _viralSkeleton = await ViralAnalyzer.decomposeViralSkeleton(title, content);
        return _viralSkeleton;
    }

    async runSkillA(payload) {
        const result = await SkillAService.run(payload);
        _accountStyleProfile = result.profileForWorkflow || null;
        _viralSkeleton = result.skeletonForWorkflow || null;
        return result;
    }

    async extractSkillAAccount(payload) {
        const result = await SkillAService.extractAccount(payload);
        _accountStyleProfile = result.profileForWorkflow || null;
        return result;
    }

    async extractSkillAPostAndTrends(payload) {
        const result = await SkillAService.extractPostAndTrends(payload);
        _viralSkeleton = result.skeletonForWorkflow || null;
        return result;
    }

    async getHotTopicsForAccount() {
        return await TopicExplorer.getHotTopicsForAccount(this.accountStyleProfile);
    }

    async searchTopicContent(topic) {
        return await TopicExplorer.searchTopicContent(topic);
    }

    async generateInitialDraft(topic, toneOverride = 'default', customInsights = '') {
        return await ContentGenerator.generateInitialDraft(
            this.accountStyleProfile, 
            this.viralSkeleton, 
            topic, 
            toneOverride, 
            customInsights
        );
    }

    async runSelfCritique(draftContent) {
        return await ContentGenerator.runSelfCritique(
            this.accountStyleProfile, 
            this.viralSkeleton, 
            draftContent
        );
    }

    async polishDraft(draftContent, critiques, topic) {
        return await ContentGenerator.polishDraft(
            this.accountStyleProfile, 
            draftContent, 
            critiques, 
            topic
        );
    }

    async refineDraft(draftContent, userPrompt, topic) {
        return await ContentGenerator.refineDraft(
            this.accountStyleProfile, 
            draftContent, 
            userPrompt, 
            topic
        );
    }
}
