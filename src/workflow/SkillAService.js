import { ConfigManager } from '../core/ConfigManager.js';

/**
 * Browser-side API client for the local Python Skill A pipeline.
 * MediaCrawler, TrendRadar and filesystem operations stay on the backend.
 */
export class SkillAService {
    static async request(path, payload) {
        const res = await fetch(path, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                config: ConfigManager.getActiveConfig(),
                payload
            })
        });

        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            throw new Error(data.message || 'Skill A 本地管线运行失败');
        }
        return data;
    }

    static async run(payload) {
        return await SkillAService.request('/api/skill-a/run', payload);
    }

    static async extractAccount(payload) {
        return await SkillAService.request('/api/skill-a/account', payload);
    }

    static async extractPostAndTrends(payload) {
        return await SkillAService.request('/api/skill-a/post-trends', payload);
    }
}
