import { ConfigManager } from '../core/ConfigManager.js';

/**
 * Browser-side API client for the local Python Skill A pipeline.
 * MediaCrawler, TrendRadar and filesystem operations stay on the backend.
 */
export class SkillAService {
    static async run(payload) {
        const res = await fetch('/api/skill-a/run', {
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
}
