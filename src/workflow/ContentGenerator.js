/** Creation stages execute on the persisted backend agent, preserving feedback. */
export class ContentGenerator {
    static async generateInitialDraft(client, profile, skeleton, topic, tone = 'default', insights = '') {
        await client.start(profile, skeleton, topic, tone, insights);
        return (await client.stage('draft')).text;
    }

    static async runSelfCritique(client, draftContent) {
        const result = await client.stage('critique', { currentDraft: draftContent });
        return result.critiques.map(c => typeof c === 'string' ? c : `${c.location || ''}：${c.evidence || ''}；${c.action || ''}`);
    }

    static async polishDraft(client, draftContent) {
        return (await client.stage('polish', { currentDraft: draftContent })).text;
    }

    static async refineDraft(client, draftContent, instruction, options = {}) {
        return (await client.stage('refine', { currentDraft: draftContent, instruction, ...options })).text;
    }
}
