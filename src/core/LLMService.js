import { AgentClient } from './AgentClient.js';

/** Analysis requests share the backend context builder with creation stages. */
export const LLMService = {
    supportsNativeWebSearch: () => false,
    callLLM: async (prompt, systemInstruction = '', options = {}) => {
        const result = await AgentClient.run('chat', {
            prompt, system: systemInstruction, stage: options.stage || 'chat',
            accountId: options.accountId, profile: options.profile, sources: options.sources
        });
        return result.text;
    }
};
