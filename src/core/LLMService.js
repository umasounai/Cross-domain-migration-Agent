import { ConfigManager } from './ConfigManager.js';

// Private helpers
const _getDefaultModel = (provider) => {
    if (provider === 'gemini') return 'gemini-2.5-flash';
    if (provider === 'openai') return 'gpt-4o-mini';
    if (provider === 'anthropic') return 'claude-3-5-sonnet-latest';
    if (provider === 'deepseek') return 'deepseek-chat';
    return '';
};

/**
 * LLMService
 * 职责范围: 封装底层的大语言模型网络请求逻辑。根据活跃配置动态选择正确的 Provider。
 * 明确不做什么: 不处理 UI 层的 Loading 动画，不知道具体的业务 Prompt。
 */
export const LLMService = {
    callLLM: async (prompt, systemInstruction = "") => {
        const config = ConfigManager.getActiveConfig();
        const provider = config.provider;
        
        if (provider === 'mock') {
            throw new Error("mock provider should not call actual LLM API");
        }

        const model = (config.modelName || _getDefaultModel(provider)).trim();
        const key = (config.apiKey || '').trim();
        const url = (config.baseUrl || '').trim();

        if (provider === 'gemini') {
            const baseUrl = url ? url.replace(/\/+$/, '') : 'https://generativelanguage.googleapis.com';
            const endpoint = `${baseUrl}/v1beta/models/${model}:generateContent?key=${key}`;
            const payload = {
                contents: [{ parts: [{ text: `${systemInstruction}\n\n${prompt}` }] }]
            };
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            if (!response.ok) {
                const err = await response.json();
                throw new Error(err.error?.message || 'Gemini API call failed');
            }
            const data = await response.json();
            return data.candidates[0].content.parts[0].text;
        } 
        
        if (provider === 'openai' || provider === 'deepseek' || provider === 'custom') {
            let endpoint = "https://api.openai.com/v1/chat/completions";
            if (provider === 'deepseek') endpoint = "https://api.deepseek.com/chat/completions";
            
            if (provider === 'custom') {
                endpoint = url;
            } else if (url) {
                // Handle OpenAI and DeepSeek custom base URLs
                const cleanUrl = url.replace(/\/+$/, '');
                if (!cleanUrl.endsWith('/chat/completions')) {
                    endpoint = provider === 'openai' ? `${cleanUrl}/v1/chat/completions` : `${cleanUrl}/chat/completions`;
                } else {
                    endpoint = url;
                }
            }
            
            if (!endpoint) throw new Error("Base URL is empty for custom provider");

            const payload = {
                model: model,
                messages: [
                    { role: "system", content: systemInstruction },
                    { role: "user", content: prompt }
                ],
                temperature: 0.7
            };
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${key}`
                },
                body: JSON.stringify(payload)
            });
            if (!response.ok) {
                const err = await response.json();
                throw new Error(err.error?.message || 'OpenAI-compatible API call failed');
            }
            const data = await response.json();
            return data.choices[0].message.content;
        }

        if (provider === 'anthropic') {
            let endpoint = url || "https://api.anthropic.com/v1/messages";
            const payload = {
                model: model,
                max_tokens: 4000,
                system: systemInstruction,
                messages: [{ role: "user", content: prompt }]
            };
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'content-type': 'application/json',
                    'x-api-key': key,
                    'anthropic-version': '2023-06-01',
                    'dangerouslyAllowBrowser': 'true'
                },
                body: JSON.stringify(payload)
            });
            if (!response.ok) {
                const err = await response.json();
                throw new Error(err.error?.message || 'Anthropic API call failed');
            }
            const data = await response.json();
            return data.content[0].text;
        }

        throw new Error("Unsupported provider");
    }
};
