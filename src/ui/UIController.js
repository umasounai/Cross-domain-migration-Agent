import { ConfigManager } from '../core/ConfigManager.js';
import { PromptLibrary } from '../data/PromptLibrary.js';
import { ProfileManager } from '../core/ProfileManager.js';
import { AgentPanel } from './AgentPanel.js';
import { StyleExtractor } from '../workflow/StyleExtractor.js';

// Will be initialized in init()
let engine = null;

// --- Global UI State ---
let currentStep = 1;
let selectedPresetAccount = '';
let selectedPresetViral = '';
let targetNiche = 'tech';
let searchMode = 'manual';
let viralMode = 'manual';
let currentSearchedTopicDetail = null;
let lastUsedTopic = '';
let lastSkillAResult = null;

export const UIController = {
    init: (workflowEngine) => {
        engine = workflowEngine;
        ConfigManager.loadConfigs();
        UIController.initEventListeners();
        new AgentPanel(engine);
        const guard = (action) => async () => {
            const buttons = ['btn-run-generation', 'btn-send-refinement'].map(id => document.getElementById(id)).filter(Boolean);
            if (buttons.some(button => button.disabled)) return;
            buttons.forEach(button => button.disabled = true);
            try { await action(); }
            finally { buttons.forEach(button => button.disabled = false); }
        };
        UIController.updateProviderStatusText();
        UIController.renderConfigsList();
        UIController.selectConfig(ConfigManager.getActiveConfig().id);

        // Export needed functions to window for HTML inline onclick
        window.switchStep = UIController.switchStep;
        window.goToStep = UIController.goToStep;
        window.toggleInputMode = UIController.toggleInputMode;
        window.toggleAccountPlatform = UIController.toggleAccountPlatform;
        window.loadAccountPreset = UIController.loadAccountPreset;
        window.setSearchNichePreset = UIController.setSearchNichePreset;
        window.handleStyleAction = UIController.handleStyleAction;
        window.loadViralPreset = UIController.loadViralPreset;
        window.analyzeViralSkeleton = UIController.analyzeViralSkeleton;
        window.runFinalGeneration = guard(UIController.runFinalGeneration);
        window.copyFinalPost = UIController.copyFinalPost;
        window.closeSettingsModal = UIController.closeSettingsModal;
        window.createNewConfig = UIController.createNewConfig;
        window.togglePasswordVisibility = UIController.togglePasswordVisibility;
        window.deleteConfig = UIController.deleteConfig;
        window.saveActiveConfig = UIController.saveActiveConfig;
        window.hideToast = UIController.hideToast;
        window.toggleViralMode = UIController.toggleViralMode;
        window.selectTrendingTopic = UIController.selectTrendingTopic;
        window.searchTrendingTopic = UIController.searchTrendingTopic;
        window.refreshRecommendedTopics = UIController.refreshRecommendedTopics;
        window.useCustomTopic = UIController.useCustomTopic;
        window.goToHotTopics = UIController.goToHotTopics;
        window.importSearchedTopicToAnalyze = UIController.importSearchedTopicToAnalyze;
        window.saveCurrentProfile = UIController.saveCurrentProfile;
        window.loadSavedProfile = UIController.loadSavedProfile;
        window.deleteSavedProfile = UIController.deleteSavedProfile;
        window.sendRefinementPrompt = guard(UIController.sendRefinementPrompt);
        window.directGenerateFromTopic = UIController.directGenerateFromTopic;
        window.addSearchLog = UIController.addSearchLog;
        window.toggleResultTab = UIController.toggleResultTab;
        window.toggleArticleExpand = UIController.toggleArticleExpand;
        window.copyArticleText = UIController.copyArticleText;
        window.runSkillA = UIController.runSkillA;
        window.selectSkillATopic = UIController.selectSkillATopic;

        // Auto sync local storage profiles to server
        UIController.syncLocalStorageToServer();
    },


    initEventListeners: () => {
        document.getElementById('btn-open-settings').addEventListener('click', () => {
            document.getElementById('settings-modal').classList.remove('hidden');
            ConfigManager.loadConfigs();
            UIController.renderConfigsList();
        });
        document.getElementById('settings-provider').addEventListener('change', UIController.onProviderChange);
    },

    // --- Config UI ---
    renderConfigsList: () => {
        const container = document.getElementById('settings-configs-list');
        if (!container) return;
        container.innerHTML = '';
        const configs = ConfigManager.getAllConfigs();
        const activeId = ConfigManager.getActiveConfig().id;

        configs.forEach(config => {
            const item = document.createElement('div');
            item.className = 'settings-config-item';
            if (config.id === activeId) item.classList.add('active-config');

            const isCurrentActive = config.id === activeId ? ' (活动)' : '';
            item.innerHTML = `<h5>${UIController.escapeHtml(config.name)}${isCurrentActive}</h5><span>提供商: ${UIController.escapeHtml(config.provider)}</span>`;
            item.onclick = () => UIController.selectConfig(config.id);
            container.appendChild(item);
        });
    },

    escapeHtml: (str) => {
        if (!str) return '';
        return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    },

    selectConfig: (id) => {
        ConfigManager.setActiveConfig(id);
        const config = ConfigManager.getActiveConfig();
        if (!config) return;

        const container = document.getElementById('settings-configs-list');
        if (container) {
            const childs = container.getElementsByClassName('settings-config-item');
            Array.from(childs).forEach(c => c.classList.remove('active-config'));
            const index = ConfigManager.getAllConfigs().findIndex(c => c.id === id);
            if (childs[index]) childs[index].classList.add('active-config');
        }

        document.getElementById('settings-id').value = config.id;
        document.getElementById('settings-name').value = config.name;
        document.getElementById('settings-provider').value = config.provider;
        document.getElementById('settings-key').value = config.apiKey;
        document.getElementById('settings-url').value = config.baseUrl || '';
        document.getElementById('settings-model').value = config.modelName || '';

        const deleteBtn = document.getElementById('btn-delete-config');
        const isLastConfig = ConfigManager.getAllConfigs().length <= 1;
        deleteBtn.disabled = isLastConfig;
        deleteBtn.style.opacity = isLastConfig ? '0.4' : '1';
        UIController.onProviderChange();
    },

    createNewConfig: () => {
        document.querySelectorAll('.settings-config-item').forEach(c => c.classList.remove('active-config'));
        document.getElementById('settings-id').value = '';
        document.getElementById('settings-name').value = '未命名配置';
        document.getElementById('settings-provider').value = 'gemini';
        document.getElementById('settings-key').value = '';
        document.getElementById('settings-url').value = '';
        document.getElementById('settings-model').value = '';

        const deleteBtn = document.getElementById('btn-delete-config');
        deleteBtn.disabled = true;
        deleteBtn.style.opacity = '0.4';
        UIController.onProviderChange();
    },

    saveActiveConfig: () => {
        const id = document.getElementById('settings-id').value;
        const name = document.getElementById('settings-name').value.trim() || '未命名配置';
        const provider = document.getElementById('settings-provider').value;
        const apiKey = document.getElementById('settings-key').value.trim();
        const baseUrl = document.getElementById('settings-url').value.trim();
        const modelName = document.getElementById('settings-model').value.trim();

        if (provider !== 'mock' && !apiKey) {
            alert('配置此提供商时 API Key 不能为空！');
            return;
        }

        const configObj = {
            id: id || 'config-' + Date.now(),
            name, provider, apiKey, baseUrl, modelName
        };

        ConfigManager.saveConfig(configObj);
        alert('配置已成功保存并应用！');

        UIController.updateProviderStatusText();
        UIController.renderConfigsList();
        UIController.selectConfig(configObj.id);
    },

    deleteConfig: () => {
        const id = document.getElementById('settings-id').value;
        if (ConfigManager.deleteConfig(id)) {
            alert('配置已删除。');
            UIController.updateProviderStatusText();
            UIController.renderConfigsList();
            UIController.selectConfig(ConfigManager.getActiveConfig().id);
        } else {
            alert('无法删除此配置！');
        }
    },

    closeSettingsModal: () => {
        document.getElementById('settings-modal').classList.add('hidden');
    },

    onProviderChange: () => {
        const provider = document.getElementById('settings-provider').value;
        const groupKey = document.getElementById('group-key');
        const groupUrl = document.getElementById('group-url');
        const groupModel = document.getElementById('group-model');
        const keyLabel = document.getElementById('label-key');
        const modelInput = document.getElementById('settings-model');

        groupKey.classList.remove('hidden');
        groupUrl.classList.remove('hidden');
        groupModel.classList.remove('hidden');

        const placeholders = {
            'gemini': ['Gemini API Key', 'gemini-2.5-flash'],
            'openai': ['OpenAI API Key', 'gpt-4o-mini'],
            'anthropic': ['Anthropic API Key', 'claude-3-5-sonnet-latest'],
            'deepseek': ['DeepSeek API Key', 'deepseek-chat'],
            'custom': ['API Key', 'custom-model-name']
        };
        if (placeholders[provider]) {
            keyLabel.innerText = placeholders[provider][0];
            modelInput.placeholder = placeholders[provider][1];
        }
    },

    togglePasswordVisibility: (id, btnEl) => {
        const input = document.getElementById(id);
        if (input.type === 'password') {
            input.type = 'text';
            btnEl.innerText = '👁️';
        } else {
            input.type = 'password';
            btnEl.innerText = '🙈';
        }
    },

    updateProviderStatusText: () => {
        const txt = document.getElementById('current-provider-txt');
        const active = ConfigManager.getActiveConfig();
        const provMap = { gemini: 'Google Gemini', openai: 'OpenAI (ChatGPT)', anthropic: 'Anthropic (Claude)', deepseek: 'DeepSeek', custom: 'Custom OpenAI' };
        txt.innerText = `${active.name} [${provMap[active.provider] || active.provider}] (${active.modelName || '默认模型'})`;
    },

    // --- Navigation ---
    switchStep: (step) => {
        if (document.getElementById(`nav-step${step}`).classList.contains('disabled')) return;
        document.querySelectorAll('.step-pane').forEach(p => p.classList.remove('active'));
        document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
        document.getElementById(`pane-step${step}`).classList.add('active');
        document.getElementById(`nav-step${step}`).classList.add('active');
        currentStep = step;
    },

    goToStep: (step) => {
        document.getElementById(`nav-step${step}`).classList.remove('disabled');
        UIController.switchStep(step);
    },

    // --- Presets ---
    loadAccountPreset: (type) => {
        selectedPresetAccount = type;
        const data = PromptLibrary.getAccountPreset(type);
        if (data) {
            document.getElementById('acc-niche').value = data.niche;
            document.getElementById('acc-posts').value = data.posts;
        }
    },

    loadViralPreset: (type) => {
        selectedPresetViral = type;
        const data = PromptLibrary.getViralPreset(type);
        if (data) {
            document.getElementById('viral-content').value = [data.title, data.content].filter(Boolean).join('\n\n');
        }
    },

    // Removed loadStep3RecommendedTopics as Step 3 topics are now directly inherited from Step 2

    syncStep3Summary: () => {
        const profile = engine.accountStyleProfile;
        const skeleton = engine.viralSkeleton;
        const personaEl = document.getElementById('summary-persona');
        if (personaEl) personaEl.innerText = profile ? profile.persona : '未提取';

        let skeletonText = '未提取';
        if (viralMode === 'trending') {
            skeletonText = '不套用骨架 (直接生成)';
        } else if (skeleton) {
            skeletonText = `解构自: ${selectedPresetViral || '自定义爆款'}`;
        }
        const skeletonEl = document.getElementById('summary-skeleton');
        if (skeletonEl) skeletonEl.innerText = skeletonText;
        const topicEl = document.getElementById('summary-topic');
        if (topicEl) topicEl.innerText = document.getElementById('custom-topic').value || '未指定';
    },

    // --- Toast & Typewriter ---
    showToast: (title, body) => {
        document.getElementById('toast-title').innerText = title;
        document.getElementById('toast-body').innerText = body;
        document.getElementById('warning-toast').classList.remove('hidden');
    },

    hideToast: () => {
        document.getElementById('warning-toast').classList.add('hidden');
    },

    typeText: (element, text, speed = 8, callback = null) => {
        element.innerHTML = '';
        let i = 0;
        let formattedText = text.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>').replace(/### (.*?)\n/g, '<h3>$1</h3>').replace(/## (.*?)\n/g, '<h2>$1</h2>');

        const interval = setInterval(() => {
            if (i < text.length) {
                element.innerText = text.substring(0, i + 1);
                i += 2;
            } else {
                clearInterval(interval);
                element.innerHTML = formattedText;
                if (callback) callback();
            }
        }, speed);
    },

    checkApiKeyConfig: () => {
        const conf = ConfigManager.getActiveConfig();
        if (conf.provider === 'mock') return true;
        if (!conf.apiKey) {
            UIController.showToast("需要 API Key", `您当前选择了 ${conf.provider} 模式。若要运行自定义分析，请配置对应的 API Key。`);
            return false;
        }
        return true;
    },

    // --- Search & Logic UI bindings ---
    toggleInputMode: (mode) => {
        searchMode = mode;
        const btnAccount = document.getElementById('tab-mode-account');
        const btnSaved = document.getElementById('tab-mode-saved');
        const fieldsAccount = document.getElementById('fields-mode-account');
        const fieldsSaved = document.getElementById('fields-mode-saved');
        const btnAnalyze = document.getElementById('btn-analyze-style');

        document.getElementById('search-logs-box').classList.add('hidden');

        // Reset active tab button classes
        if (btnAccount) btnAccount.classList.remove('active');
        if (btnSaved) btnSaved.classList.remove('active');

        // Hide all fields
        if (fieldsAccount) fieldsAccount.classList.add('hidden');
        if (fieldsSaved) fieldsSaved.classList.add('hidden');

        if (mode === 'saved') {
            if (btnSaved) btnSaved.classList.add('active');
            if (fieldsSaved) fieldsSaved.classList.remove('hidden');
            if (btnAnalyze) btnAnalyze.classList.add('hidden');
            UIController.renderSavedProfilesList();
        } else {
            // 'account' (default): pick platform, then analyze by link or representative posts
            if (btnAccount) btnAccount.classList.add('active');
            if (fieldsAccount) fieldsAccount.classList.remove('hidden');
            const platform = document.getElementById('acc-platform')?.value || 'wechat';
            UIController.toggleAccountPlatform(platform);
        }
    },

    toggleAccountPlatform: (platform) => {
        const panelWechat = document.getElementById('platform-panel-wechat');
        const panelXhs = document.getElementById('platform-panel-xiaohongshu');
        const panelZhihu = document.getElementById('platform-panel-zhihu');
        const manualBlock = document.getElementById('manual-posts-block');
        const btnAnalyze = document.getElementById('btn-analyze-style');
        const btnIcon = document.getElementById('btn-analyze-icon');
        const btnText = document.getElementById('btn-analyze-text');
        const logsBox = document.getElementById('search-logs-box');

        if (panelWechat) panelWechat.classList.toggle('hidden', platform !== 'wechat');
        if (panelXhs) panelXhs.classList.toggle('hidden', platform !== 'xiaohongshu');
        if (panelZhihu) panelZhihu.classList.toggle('hidden', platform !== 'zhihu');
        if (logsBox) logsBox.classList.add('hidden');

        if (platform === 'xiaohongshu') {
            // 小红书走自带的「提取账号风格」按钮（含主页链接 + 手动样本），隐藏通用入口
            if (manualBlock) manualBlock.classList.add('hidden');
            if (btnAnalyze) btnAnalyze.classList.add('hidden');
        } else {
            // 公众号 / 知乎：可填链接，也可在下方用代表帖子分析
            if (manualBlock) manualBlock.classList.remove('hidden');
            if (btnAnalyze) {
                btnAnalyze.classList.remove('hidden');
                if (btnIcon) btnIcon.innerText = '✨';
                if (btnText) btnText.innerText = '提取风格指纹';
            }
        }
    },

    setSearchNichePreset: (name) => {
        document.getElementById('acc-search-name').value = name;
    },

    addSearchLog: (text, type = 'info') => {
        const box = document.getElementById('search-logs-box');
        if (!box) return;
        
        const line = document.createElement('div');
        line.className = `log-line ${type}`;
        
        const timestamp = new Date().toLocaleTimeString();
        line.innerText = `[${timestamp}] ${text}`;
        box.appendChild(line);
        box.scrollTop = box.scrollHeight;
    },

    runSkillA: async () => {
        if (!UIController.checkApiKeyConfig()) return;

        const runBtn = document.getElementById('btn-run-skill-a');
        const statusBox = document.getElementById('skill-a-status');
        const logsBox = document.getElementById('skill-a-logs');
        const sourceBox = document.getElementById('skill-a-source-summary');

        const payload = {
            mode: 'account_profile',
            creatorUrl: document.getElementById('skill-a-creator-url')?.value.trim() || '',
            manualHistory: document.getElementById('skill-a-manual-history')?.value.trim() || '',
            targetDomain: document.getElementById('skill-a-target-domain')?.value.trim() || '',
            desiredTone: document.getElementById('skill-a-desired-tone')?.value.trim() || '',
            creatorSampleCount: Number(document.getElementById('skill-a-sample-count')?.value || 3)
        };

        if (!payload.creatorUrl && !payload.manualHistory) {
            alert('请填写目标账号主页链接，或粘贴手动账号样本。');
            return;
        }

        try {
            if (runBtn) runBtn.disabled = true;
            if (sourceBox) sourceBox.classList.add('hidden');
            if (logsBox) {
                logsBox.classList.remove('hidden');
                logsBox.innerHTML = '';
            }
            if (statusBox) {
                statusBox.classList.remove('hidden');
                statusBox.innerHTML = `
                    <div class="skill-a-success">
                        正在提取小红书账号风格：如弹出浏览器登录页，请完成登录；系统最多会等待 10 分钟。
                    </div>`;
            }

            const result = await engine.runSkillA(payload);
            lastSkillAResult = result;
            selectedPresetAccount = '';

            document.getElementById('acc-niche').value = payload.targetDomain || '';
            document.getElementById('acc-posts').value = result.cleanInputs?.user_history_clean || payload.manualHistory || '';

            UIController.displayStyleResults({ autoAdvance: false, skipRecommendedTopics: true, autoSave: false });
            UIController.renderSkillAResult(result);
            document.getElementById('nav-step2').classList.remove('disabled');

            if (statusBox) {
                statusBox.innerHTML = `
                    <div class="skill-a-success">
                        <strong>账号风格提取完成。</strong>
                        已把账号风格指纹写入主工作流。下一步再添加爆款链接或正文，拆解要仿写的帖子结构。
                        <div class="skill-a-status-actions">
                            <button type="button" class="btn btn-secondary btn-sm" onclick="goToStep(2)">进入第二步：爆款骨架与热点</button>
                        </div>
                    </div>`;
            }
        } catch (e) {
            if (statusBox) {
                statusBox.innerHTML = `<div class="skill-a-error">Skill A 运行失败：${UIController.escapeHtml(e.message)}</div>`;
            }
        } finally {
            if (runBtn) runBtn.disabled = false;
        }
    },

    renderSkillAResult: (result) => {
        const logsBox = document.getElementById('skill-a-logs');
        if (logsBox) {
            logsBox.innerHTML = '';
            (result.logs || []).forEach(log => {
                const line = document.createElement('div');
                line.className = 'log-line info';
                line.innerText = log;
                logsBox.appendChild(line);
            });
            logsBox.scrollTop = logsBox.scrollHeight;
        }

        const container = document.getElementById('skill-a-topic-options');
        UIController.renderSkillASourceSummary(result);
        if (result.mode !== 'account_profile') {
            UIController.renderSkillATrendInsights(result);
        }
        if (!container) return;
        const topics = result.topicOptions || [];
        container.classList.remove('hidden');
        if (!topics.length) {
            container.innerHTML = '<div class="empty-state-mini"><p>Skill A 没有返回可选迁移方向。</p></div>';
            return;
        }

        container.innerHTML = topics.map((topic, index) => `
            <button type="button" class="skill-a-topic-card" onclick="selectSkillATopic(${index})">
                <strong>${UIController.escapeHtml(topic.title_idea || `迁移方向 ${index + 1}`)}</strong>
                <span>${UIController.escapeHtml(topic.target_reader || '')}</span>
                <em>${UIController.escapeHtml(topic.migration_logic || '')}</em>
                <small>${UIController.escapeHtml(topic.used_trend || '热点使用：未说明')}</small>
            </button>
        `).join('');
    },

    renderSkillASourceSummary: (result) => {
        const box = document.getElementById('skill-a-source-summary');
        if (!box) return;
        const sourceInfo = result.sourceMeta?.sourceInfo || {};
        const viral = sourceInfo.viral || {};
        const creator = sourceInfo.creator || {};
        const trends = sourceInfo.trends || {};

        const viralModeMap = {
            mediacrawler: 'MediaCrawler 成功提取爆款笔记',
            manual: '使用手动爆款文本',
            fallback: '爆款抓取失败，使用手动爆款文本'
        };
        const creatorModeMap = {
            mediacrawler_profile: 'MediaCrawler 从账号主页少量提取样本',
            playwright_profile: '已登录浏览器从账号主页提取样本',
            manual: '使用手动账号样本',
            fallback: '账号主页抓取失败，使用手动样本'
        };

        const viralHtml = viral.mode ? `
                <div class="skill-a-source-item">
                    <b>爆款帖子</b>
                    <span>${UIController.escapeHtml(viralModeMap[viral.mode] || viral.mode || '未记录')}</span>
                    <small>文本长度：${Number(viral.contentLength || 0)} 字；一级评论：${viral.commentEnabled ? `${Number(viral.commentCount || 0)} 条` : '未抓取'}</small>
                </div>` : '';
        const trendsHtml = trends.mode ? `
                <div class="skill-a-source-item">
                    <b>热点弹药</b>
                    <span>TrendRadar 相关性筛选</span>
                    <small>候选：${Number(trends.candidateCount || 0)} 条；展示：${Number(trends.displayCount || 0)} 条；推荐：${Number(trends.recommendedCount || 0)} 条${Array.isArray(trends.searchQueries) && trends.searchQueries.length ? `；检索词：${UIController.escapeHtml(trends.searchQueries.join('、'))}` : ''}</small>
                </div>` : '';

        box.classList.remove('hidden');
        box.innerHTML = `
            <div class="skill-a-section-title">提取来源摘要</div>
            <div class="skill-a-source-grid">
                ${viralHtml}
                <div class="skill-a-source-item">
                    <b>目标账号</b>
                    <span>${UIController.escapeHtml(creatorModeMap[creator.mode] || creator.mode || '未记录')}</span>
                    <small>样本数：${Number(creator.sampleCount || 0)} 篇；文本长度：${Number(creator.contentLength || 0)} 字</small>
                </div>
                ${trendsHtml}
            </div>
        `;
    },

    renderSkillATrendInsights: (result) => {
        const box = document.getElementById('skill-a-trend-insights');
        if (!box) return;
        const items = result.trendInsights?.items || [];
        box.classList.remove('hidden');

        if (!items.length) {
            box.innerHTML = `
                <div class="skill-a-section-title">相关热点筛选</div>
                <div class="empty-state-mini"><p>没有读取到热点候选；本次选题会避免硬蹭热点。</p></div>`;
            return;
        }

        box.innerHTML = `
            <div class="skill-a-section-title">相关热点筛选</div>
            <div class="skill-a-trend-grid">
                ${items.map(item => `
                    <div class="skill-a-trend-card ${item.fitLevel === '高相关' ? 'hot' : item.fitLevel === '中相关' ? 'warm' : ''}">
                        <div class="skill-a-trend-head">
                            <span>${UIController.escapeHtml(item.fitLevel || '弱相关')}</span>
                            <em>${UIController.escapeHtml(item.platformName || '')} #${Number(item.rank || 0)}</em>
                        </div>
                        <strong>${UIController.escapeHtml(item.title || '')}</strong>
                        <p>${UIController.escapeHtml(item.reason || '')}</p>
                        <small>${UIController.escapeHtml(item.usageSuggestion || '')}</small>
                    </div>
                `).join('')}
            </div>
        `;
    },

    selectSkillATopic: (index) => {
        const topic = lastSkillAResult?.topicOptions?.[index];
        if (!topic) return;

        const selectedTitle = topic.title_idea || '';
        document.getElementById('custom-topic').value = selectedTitle;
        const displayEl = document.getElementById('display-custom-topic');
        if (displayEl) displayEl.innerText = selectedTitle;
        const hotImpactDisplay = document.getElementById('display-hot-impact');
        if (hotImpactDisplay) {
            hotImpactDisplay.value = topic.used_trend && !topic.used_trend.includes('未使用')
                ? `本次会把“${topic.used_trend}”作为选题背景或现实案例使用。`
                : '本方向未强行使用热点，生成时以爆款骨架和账号痛点为主。';
        }
        const insightsEl = document.getElementById('custom-insights');
        if (insightsEl) {
            insightsEl.value = [
                topic.content_angle ? `正文展开：${topic.content_angle}` : '',
                topic.used_trend ? `热点使用：${topic.used_trend}` : '',
                topic.risk_note ? `避坑提醒：${topic.risk_note}` : ''
            ].filter(Boolean).join('\n');
        }

        lastUsedTopic = selectedTitle;
        UIController.syncStep3Summary();
        UIController.goToStep(3);
    },

    handleStyleAction: async () => {
        if (!UIController.checkApiKeyConfig()) return;
        const platform = document.getElementById('acc-platform')?.value || 'wechat';
        const searchNameId = platform === 'zhihu' ? 'acc-search-name-zhihu' : 'acc-search-name';
        const link = document.getElementById(searchNameId)?.value.trim() || '';
        const niche = document.getElementById('acc-niche')?.value.trim() || '';
        const posts = document.getElementById('acc-posts')?.value.trim() || '';

        if (!link && !posts) {
            alert('请填写账号链接 / 名称，或在下方粘贴代表帖子。');
            return;
        }

        document.getElementById('style-empty').classList.add('hidden');
        document.getElementById('style-loading').classList.remove('hidden');
        document.getElementById('style-results').classList.add('hidden');

        try {
            if (link) {
                // 通过链接 / 账号名分析
                const logsBox = document.getElementById('search-logs-box');
                logsBox.classList.remove('hidden');
                logsBox.innerHTML = '';
                await engine.extractStyleFromSearch(link);
            } else {
                // 通过代表帖子分析
                await engine.extractStyle(niche, posts);
            }
            UIController.displayStyleResults();
        } catch (e) {
            alert(`提取失败: ${e.message}`);
            document.getElementById('style-empty').classList.remove('hidden');
            document.getElementById('style-loading').classList.add('hidden');
        }
    },

    displayStyleResults: (options = {}) => {
        const profile = engine.accountStyleProfile;
        document.getElementById('style-empty').classList.add('hidden');
        document.getElementById('style-loading').classList.add('hidden');
        document.getElementById('style-results').classList.remove('hidden');

        document.getElementById('profile-positioning').innerText = profile.positioning || profile.account_positioning || '-';
        document.getElementById('profile-persona').innerText = profile.persona || '-';
        document.getElementById('profile-audience').innerText = profile.audience || '-';
        document.getElementById('profile-content').innerText = profile.content || profile.content_goal || '-';
        document.getElementById('profile-language').innerText = profile.language || '-';
        document.getElementById('profile-visual').innerText = profile.visual || '-';
        document.getElementById('profile-emotion').innerText = profile.emotion || '-';
        document.getElementById('profile-interaction').innerText = profile.interaction || '-';
        document.getElementById('profile-conversion').innerText = profile.conversion || '-';

        // Render structure as tags
        const structContainer = document.getElementById('profile-structure');
        if (structContainer) {
            structContainer.innerHTML = '';
            const structData = profile.structure || profile.preferred_structure || [];
            const list = Array.isArray(structData) ? structData : [structData];
            list.forEach(s => {
                const span = document.createElement('span');
                span.className = 'tag';
                span.innerText = s;
                structContainer.appendChild(span);
            });
        }

        // Render crawled articles
        const crawledArticlesListContainer = document.getElementById('crawled-articles-list-container');
        const articlesCountSpan = document.getElementById('crawled-articles-count');
        if (crawledArticlesListContainer && articlesCountSpan) {
            const articles = profile.articles || [];
            articlesCountSpan.innerText = articles.length;
            
            if (articles.length === 0) {
                crawledArticlesListContainer.innerHTML = `
                    <div class="empty-state">
                        <p>该报告未包含已抓取的推文样本（可能为手动粘贴导入）。</p>
                    </div>`;
            } else {
                crawledArticlesListContainer.innerHTML = '';
                articles.forEach((art, idx) => {
                    const artCard = document.createElement('div');
                    artCard.className = 'crawled-article-card';
                    
                    const formatClass = {
                        '口播': 'badge-format-kb',
                        '图文': 'badge-format-tw',
                        '剧情': 'badge-format-jq',
                        '清单': 'badge-format-qd',
                        '问答': 'badge-format-wd'
                    }[art.format] || 'badge-format-default';
                    
                    artCard.innerHTML = `
                        <div class="crawled-article-header" onclick="toggleArticleExpand(${idx})">
                            <div class="crawled-article-title-row">
                                <span class="crawled-article-num">#${idx + 1}</span>
                                <h4 class="crawled-article-title">${UIController.escapeHtml(art.title)}</h4>
                                <span class="crawled-article-toggle-icon" id="article-toggle-icon-${idx}">▼</span>
                            </div>
                            <div class="crawled-article-meta-row">
                                <span class="badge ${formatClass}">${UIController.escapeHtml(art.format || '口播')}</span>
                                <span class="crawled-article-time">🕒 ${UIController.escapeHtml(art.publish_time || '未知时间')}</span>
                                <span class="crawled-article-stats">👍 ${UIController.escapeHtml(art.likes || 'N/A (微信防爬限制)')}</span>
                            </div>
                        </div>
                        <div class="crawled-article-body hidden" id="article-body-${idx}">
                            <div class="crawled-article-actions">
                                <button type="button" class="btn btn-secondary btn-xs" onclick="copyArticleText(${idx})">📋 复制正文</button>
                            </div>
                            <pre class="crawled-article-content">${UIController.escapeHtml(art.content)}</pre>
                        </div>
                    `;
                    crawledArticlesListContainer.appendChild(artCard);
                });
            }
        }

        // Reset to profile tab by default
        UIController.toggleResultTab('profile');

        // Update target niche display in Step 3
        const targetNicheDisplay = document.getElementById('display-target-niche');
        if (targetNicheDisplay) {
            targetNicheDisplay.value = profile.positioning || profile.account_positioning || '';
        }

        // Proactively load recommended topics for Step 2
        if (options.skipRecommendedTopics !== true) {
            UIController.loadRecommendedTopics();
        }

        UIController.syncStep3Summary();
        
        // Auto-save the style profile to local project
        if (options.autoSave !== false) {
            UIController.saveCurrentProfile(true);
        }
        
        document.getElementById('nav-step2').classList.remove('disabled');
        // 默认不自动跳转，让用户自行点击进入第二步（仅在显式 autoAdvance:true 时跳转）
        if (options.autoAdvance === true) {
            UIController.goToStep(2);
        }
    },

    toggleViralMode: (mode) => {
        viralMode = mode;
        const btnManual = document.getElementById('tab-viral-manual');
        const btnTrending = document.getElementById('tab-viral-trending');
        const fieldsManual = document.getElementById('fields-viral-manual');
        const fieldsTrending = document.getElementById('fields-viral-trending');
        const outputCard = document.getElementById('viral-output-card');

        if (mode === 'manual') {
            btnManual.classList.add('active');
            btnTrending.classList.remove('active');
            fieldsManual.classList.remove('hidden');
            fieldsTrending.classList.add('hidden');
            // 手动模式才展示「爆款骨架」输出框
            if (outputCard) outputCard.classList.remove('hidden');
        } else {
            btnManual.classList.remove('active');
            btnTrending.classList.add('active');
            fieldsManual.classList.add('hidden');
            fieldsTrending.classList.remove('hidden');
            // 热门话题页不再展示爆款骨架输出框
            if (outputCard) outputCard.classList.add('hidden');

            // Reload topics to ensure they align with the latest extracted profile
            UIController.loadRecommendedTopics();
        }
    },

    renderRecommendedTopicChips: (container, items, opts = {}) => {
        container.innerHTML = '';
        if (Array.isArray(opts.searchQueries) && opts.searchQueries.length) {
            const meta = document.createElement('div');
            meta.className = 'empty-state-mini';
            meta.style.cssText = 'grid-column:1/-1;font-size:12px;color:var(--color-text-muted);padding:2px 0 8px 0;';
            const period = opts.windowDays ? `近 ${opts.windowDays} 天 · ` : '';
            meta.textContent = `${period}检索词：${opts.searchQueries.join('、')}`;
            container.appendChild(meta);
        }
        (items || []).forEach((item) => {
            const title = typeof item === 'string' ? item : (item.title || '');
            if (!title) return;
            const chip = document.createElement('div');
            chip.className = 'topic-chip';
            const sourceLine = [item.platformName || item.source, item.publishedAt].filter(Boolean).join(' · ');
            chip.innerHTML = `
                <span class="topic-text">${UIController.escapeHtml(title)}</span>
                ${sourceLine ? `<small style="display:block;grid-column:1/-1;margin-top:4px;color:var(--color-text-muted);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${UIController.escapeHtml(sourceLine)}</small>` : ''}
            `;
            if (item.usageSuggestion || item.platformName || item.reason || item.snippet) {
                chip.title = [
                    item.platformName ? `来源: ${item.platformName}` : '',
                    item.publishedAt ? `时间: ${item.publishedAt}` : '',
                    item.searchQuery ? `检索词: ${item.searchQuery}` : '',
                    item.snippet || '',
                    item.reason || '',
                    item.usageSuggestion || ''
                ].filter(Boolean).join('\n');
            }
            chip.onclick = () => UIController.selectTrendingTopic(item, chip);
            container.appendChild(chip);
        });
        if ('hasMore' in opts && !opts.hasMore && (items || []).length) {
            const note = document.createElement('div');
            note.className = 'empty-state-mini';
            note.style.cssText = 'grid-column:1/-1;font-size:11px;color:var(--color-text-muted);padding:4px 0;';
            note.textContent = '已是较相关的最后一批，再点“换一批”将重新轮换。';
            container.appendChild(note);
        }
    },

    // 记录本轮已经展示过的热点标题，供“换一批”翻页时排除
    _shownTrendTitles: [],
    _lastTrendSearchQueries: [],

    _setRefreshTopicsDisabled: (disabled) => {
        const btn = document.getElementById('refresh-hot-topics-btn');
        if (btn) btn.disabled = disabled;
    },

    refreshRecommendedTopics: async () => {
        await UIController.loadRecommendedTopics({ reset: false });
    },

    buildAccountTrendContext: (profile) => {
        const value = (v) => (typeof v === 'string' ? v.trim() : '');
        const raw = profile?.rawSkillA || {};
        const targetParts = [
            document.getElementById('acc-niche')?.value,
            profile?.positioning,
            profile?.account_positioning,
            profile?.content,
            profile?.content_goal,
            raw.domain,
            raw.positioning
        ].map(value).filter(Boolean);

        const articles = Array.isArray(profile?.articles) ? profile.articles : [];
        const articleText = articles.map((art, idx) => {
            const title = value(art?.title);
            const content = value(art?.content);
            return [title ? `标题${idx + 1}: ${title}` : '', content ? `正文${idx + 1}: ${content}` : '']
                .filter(Boolean)
                .join('\n');
        }).filter(Boolean).join('\n\n');

        const rawParts = [
            raw.domain,
            raw.positioning,
            raw.tone,
            Array.isArray(raw.audience_pain_points) ? raw.audience_pain_points.join('；') : raw.audience_pain_points,
            Array.isArray(raw.content_boundaries) ? raw.content_boundaries.join('；') : raw.content_boundaries,
            Array.isArray(raw.writing_rules) ? raw.writing_rules.join('；') : raw.writing_rules,
        ].map(value).filter(Boolean);

        const userHistory = [
            document.getElementById('acc-posts')?.value,
            profile?.audience ? `受众痛点: ${profile.audience}` : '',
            profile?.language ? `语言风格: ${profile.language}` : '',
            profile?.structure ? `内容结构: ${Array.isArray(profile.structure) ? profile.structure.join('；') : profile.structure}` : '',
            rawParts.length ? `SkillA画像: ${rawParts.join('；')}` : '',
            articleText
        ].map(value).filter(Boolean).join('\n\n');

        return {
            targetDomain: [...new Set(targetParts)].join(' / '),
            userHistory,
            accountProfile: profile
        };
    },

    loadRecommendedTopics: async (opts = {}) => {
        const { reset = true } = opts;
        const container = document.getElementById('viral-hot-topics-container');
        if (!container) return;

        const profile = engine.accountStyleProfile;
        if (!profile) {
            container.innerHTML = `
                <div class="empty-state-mini">
                    <p>请先在第一步中提取风格指纹以获得推荐</p>
                </div>`;
            UIController._shownTrendTitles = [];
            return;
        }

        if (reset) UIController._shownTrendTitles = [];

        container.innerHTML = '<div class="loading-state-mini" style="grid-column:1/-1;text-align:center;padding:20px;font-size:12px;color:var(--color-text-muted);"><div class="spinner" style="width:20px;height:20px;margin:0 auto 10px auto;"></div>正在搜索近期网页并筛选账号选题...</div>';
        UIController._setRefreshTopicsDisabled(true);

        try {
            if (ConfigManager.getActiveConfig().provider === 'mock') {
                const niche = document.getElementById('acc-niche').value || profile.positioning || profile.account_positioning || '';
                const mockTopics = PromptLibrary.getMockRecommendedTopics(niche).map(t => ({ title: t }));
                // mock 模式下“换一批”做一次轮转，给出不同顺序的占位话题
                if (!reset) mockTopics.push(mockTopics.shift());
                UIController.renderRecommendedTopicChips(container, mockTopics);
                return;
            }

            let trendItems = [];
            let hasMore = false;
            let windowDays;
            let searchError = '';
            try {
                const trendContext = UIController.buildAccountTrendContext(profile);
                const trendResult = await engine.runSkillA({
                    mode: 'account_trends',
                    targetDomain: trendContext.targetDomain,
                    userHistory: trendContext.userHistory,
                    accountProfile: trendContext.accountProfile,
                    excludeTitles: UIController._shownTrendTitles,
                    pageSize: 8
                });
                trendItems = trendResult?.trendInsights?.items || [];
                hasMore = !!trendResult?.trendInsights?.has_more;
                windowDays = trendResult?.trendInsights?.search_window_days;
                searchError = trendResult?.trendInsights?.search_error || '';
                const searchQueries = trendResult?.trendInsights?.search_queries
                    || trendResult?.sourceMeta?.sourceInfo?.trends?.searchQueries
                    || [];
                UIController._lastTrendSearchQueries = Array.isArray(searchQueries) ? searchQueries : [];
            } catch (trendErr) {
                console.warn('近期网页检索失败:', trendErr);
                searchError = trendErr.message || '网页搜索暂不可用。';
                UIController._lastTrendSearchQueries = [];
            }

            // “换一批”取不到新热点：说明候选已看完，回到第一页重新轮转
            if (!trendItems.length && !reset && UIController._shownTrendTitles.length) {
                UIController._shownTrendTitles = [];
                return UIController.loadRecommendedTopics({ reset: true });
            }

            if (trendItems.length) {
                trendItems.forEach(it => { if (it.title) UIController._shownTrendTitles.push(it.title); });
                UIController.renderRecommendedTopicChips(container, trendItems, {
                    hasMore,
                    windowDays,
                    searchQueries: UIController._lastTrendSearchQueries
                });
                return;
            }

            UIController.renderRecommendedTopicChips(container, [], {
                windowDays,
                searchQueries: UIController._lastTrendSearchQueries
            });
            const note = document.createElement('div');
            note.className = 'empty-state-mini';
            note.style.cssText = 'grid-column:1/-1;';
            note.textContent = ['本次没有找到与账号足够相关的近期线索。', searchError, '也可以在下方输入具体主题继续搜索。'].filter(Boolean).join(' ');
            container.appendChild(note);
        } catch (e) {
            container.innerHTML = `
                <div class="empty-state-mini" style="color:var(--color-danger)">
                    <p>加载推荐话题失败: ${e.message}</p>
                </div>`;
        } finally {
            UIController._setRefreshTopicsDisabled(false);
        }
    },

    selectTrendingTopic: async (topicItem, chipEl) => {
        document.querySelectorAll('.trending-topics-grid .topic-chip').forEach(c => c.classList.remove('selected'));
        if (chipEl) chipEl.classList.add('selected');

        const title = typeof topicItem === 'string' ? topicItem : (topicItem?.title || '');
        await UIController.fetchAndShowTopicDetail(title, typeof topicItem === 'object' ? topicItem : null);
    },

    searchTrendingTopic: async () => {
        const input = document.getElementById('viral-topic-search-input');
        const topic = input.value.trim();
        if (!topic) {
            alert('请输入要搜索的热点话题！');
            return;
        }
        
        // Remove selection from chips since we are searching manually
        document.querySelectorAll('.trending-topics-grid .topic-chip').forEach(c => c.classList.remove('selected'));
        await UIController.fetchAndShowTopicDetail(topic);
    },

    fetchAndShowTopicDetail: async (topic, seedItem = null) => {
        const detailBox = document.getElementById('searched-topic-detail');
        detailBox.classList.remove('hidden');

        // 「结合爆款骨架与该话题生成」仅在已分析过爆款骨架时出现
        const combineBtn = document.getElementById('btn-combine-skeleton-topic');
        if (combineBtn) combineBtn.classList.toggle('hidden', !engine.viralSkeleton);

        document.getElementById('detail-topic-title').innerText = topic;
        document.getElementById('detail-topic-overview').innerText = '正在联网搜索并分析话题...';
        document.getElementById('detail-topic-sample').innerText = '正在生成典型爆款样本...';
        const newsBox = document.getElementById('detail-topic-news-results');
        const impactBox = document.getElementById('detail-topic-impact');
        if (newsBox) newsBox.innerText = '正在读取实时搜索结果...';
        if (impactBox) impactBox.innerText = '正在判断热点在后续生成中的作用...';
        
        try {
            const details = await engine.searchTopicContent(topic, seedItem);
            
            currentSearchedTopicDetail = details;
            
            document.getElementById('detail-topic-overview').innerText = details.overview || '';
            document.getElementById('detail-topic-sample').innerText = details.sampleContent || '';
            if (impactBox) impactBox.innerText = details.hotImpact || '该热点将作为话题背景和开头钩子使用。';
            if (newsBox) {
                const results = details.webResults || [];
                if (!results.length) {
                    const queryText = details.searchQuery ? `实际检索词：${UIController.escapeHtml(details.searchQuery)}` : '';
                    const errorText = details.searchError ? `；原因：${UIController.escapeHtml(details.searchError)}` : '';
                    newsBox.innerHTML = `<div class="empty-state-mini"><p>没有拿到实时搜索结果。${queryText ? `<br>${queryText}${errorText}` : ''}</p></div>`;
                } else {
                    const queryText = details.searchQuery
                        ? `<div class="empty-state-mini" style="margin-bottom:8px;"><p>实际检索词：${UIController.escapeHtml(details.searchQuery)}</p></div>`
                        : '';
                    newsBox.innerHTML = results.map((item, i) => `
                        <a class="topic-news-item" href="${UIController.escapeHtml(item.url || '#')}" target="_blank" rel="noopener noreferrer">
                            <strong>${i + 1}. ${UIController.escapeHtml(item.title || '')}</strong>
                            <span>${UIController.escapeHtml(item.source || '实时搜索')} ${item.publishedAt ? `｜${UIController.escapeHtml(item.publishedAt)}` : ''}</span>
                        </a>
                    `).join('');
                    newsBox.innerHTML = queryText + newsBox.innerHTML;
                }
            }
        } catch (e) {
            document.getElementById('detail-topic-overview').innerText = '搜索失败！';
            document.getElementById('detail-topic-sample').innerText = e.message;
            if (newsBox) newsBox.innerText = '联网搜索失败。';
            if (impactBox) impactBox.innerText = '无法判断热点作用。';
        }
    },

    importSearchedTopicToAnalyze: () => {
        if (!currentSearchedTopicDetail) {
            alert('没有可选择的话题内容！');
            return;
        }
        if (!engine.viralSkeleton) {
            alert('请先在「手动粘贴」中提取爆款骨架，才能结合骨架与该话题生成。');
            return;
        }

        const topicTitle = document.getElementById('detail-topic-title').innerText;
        lastUsedTopic = topicTitle;

        // 结合已有爆款骨架与该热点话题生成：保留骨架，仅把话题设为目标主题
        document.getElementById('custom-topic').value = topicTitle;
        UIController.applyTopicImpactToInsights(topicTitle, currentSearchedTopicDetail);

        // 走套用骨架的生成路径
        viralMode = 'manual';
        UIController.syncStep3Summary();
        UIController.goToStep(3);
        setTimeout(() => window.runFinalGeneration(), 300);
    },

    directGenerateFromTopic: () => {
        if (!currentSearchedTopicDetail) {
            alert('没有可选择的话题内容！');
            return;
        }

        const topicTitle = document.getElementById('detail-topic-title').innerText;
        lastUsedTopic = topicTitle;

        // Clear the skeleton in the engine
        engine.setViralSkeleton(null);
        selectedPresetViral = '';

        // Prefill custom-topic in Step 3
        document.getElementById('custom-topic').value = topicTitle;
        const displayEl = document.getElementById('display-custom-topic');
        if (displayEl) displayEl.innerText = topicTitle;
        UIController.applyTopicImpactToInsights(topicTitle, currentSearchedTopicDetail);

        // Set the mode flag to trending to skip skeleton check
        viralMode = 'trending';

        UIController.syncStep3Summary();
        UIController.goToStep(3);

        // Auto-run first generation to show a draft immediately
        setTimeout(() => {
            window.runFinalGeneration();
        }, 300);
    },

    useCustomTopic: () => {
        const input = document.getElementById('viral-custom-topic-input');
        const topic = input ? input.value.trim() : '';
        if (!topic) { alert('请输入一个自定义话题。'); return; }
        if (!engine.accountStyleProfile) { alert('请先在第一步完成账号风格提取！'); UIController.switchStep(1); return; }

        lastUsedTopic = topic;
        // 自定义话题路径：不套用爆款骨架，直接围绕话题生成
        engine.setViralSkeleton(null);
        selectedPresetViral = '';
        viralMode = 'trending';

        document.getElementById('custom-topic').value = topic;
        const displayEl = document.getElementById('display-custom-topic');
        if (displayEl) displayEl.innerText = topic;

        const insightsEl = document.getElementById('custom-insights');
        if (insightsEl) insightsEl.value = `【自定义话题】${topic}`;
        const hotImpactDisplay = document.getElementById('display-hot-impact');
        if (hotImpactDisplay) hotImpactDisplay.value = '围绕你的自定义话题创作，不强行套用外部热点。';

        UIController.syncStep3Summary();
        UIController.goToStep(3);
        // 这是用户明确点击的“生成”动作，直接出初稿
        setTimeout(() => window.runFinalGeneration(), 300);
    },

    goToHotTopics: () => {
        UIController.toggleViralMode('trending');
        document.getElementById('fields-viral-trending')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    },

    applyTopicImpactToInsights: (topicTitle, detail) => {
        const insightsEl = document.getElementById('custom-insights');
        const hotImpactDisplay = document.getElementById('display-hot-impact');
        if (hotImpactDisplay) {
            hotImpactDisplay.value = detail.hotImpact || '该热点将作为话题背景和开头钩子使用。';
        }
        if (!insightsEl || !detail) return;
        const webLines = (detail.webResults || []).slice(0, 3).map((item, i) => `${i + 1}. ${item.title}${item.source ? `｜${item.source}` : ''}`);
        const block = [
            `【选中热点】${topicTitle}`,
            detail.hotImpact ? `【热点作用】${detail.hotImpact}` : '',
            detail.overview ? `【实时背景】${detail.overview}` : '',
            webLines.length ? `【搜索来源】\n${webLines.join('\n')}` : ''
        ].filter(Boolean).join('\n');

        const oldValue = insightsEl.value.trim();
        insightsEl.value = oldValue ? `${oldValue}\n\n${block}` : block;
    },


    analyzeViralSkeleton: async () => {
        if (!UIController.checkApiKeyConfig()) return;
        document.getElementById('viral-empty').classList.add('hidden');
        document.getElementById('viral-loading').classList.remove('hidden');
        document.getElementById('viral-results').classList.add('hidden');

        const content = document.getElementById('viral-content').value.trim();
        const viralUrl = document.getElementById('skill-a-viral-url')?.value.trim() || '';

        if (!viralUrl && !content) {
            alert('请填写小红书 / 知乎爆款链接，或粘贴爆款正文。');
            document.getElementById('viral-empty').classList.remove('hidden');
            document.getElementById('viral-loading').classList.add('hidden');
            return;
        }

        try {
            if (ConfigManager.getActiveConfig().provider === 'mock') {
                setTimeout(() => {
                    const type = selectedPresetViral || 'recipe';
                    engine.setViralSkeleton(PromptLibrary.getViralPreset(type).skeleton);
                    UIController.displayViralResults();
                }, 1500);
            } else {
                let article = { title: content.split('\n')[0]?.slice(0, 80) || '参考内容', content };
                if (viralUrl) {
                    try { article = await StyleExtractor.collectPost(viralUrl, document.getElementById('viral-collection-strategy')?.value || 'auto'); }
                    catch (error) { if (!content) throw error; }
                }
                document.getElementById('viral-content').value = article.content;
                await engine.decomposeViralSkeleton(article.title || '参考内容', article.content);
                UIController.displayViralResults();
            }
        } catch (e) {
            alert(`解构失败: ${e.message}`);
            document.getElementById('viral-empty').classList.remove('hidden');
            document.getElementById('viral-loading').classList.add('hidden');
        }
    },

    displayViralResults: (options = {}) => {
        const skeleton = engine.viralSkeleton;
        document.getElementById('viral-loading').classList.add('hidden');
        document.getElementById('viral-results').classList.remove('hidden');

        document.getElementById('sk-hook').innerText = skeleton.hook || '-';
        document.getElementById('sk-emotion').innerText = skeleton.emotion || '-';
        document.getElementById('sk-driver').innerText = skeleton.driver || '-';

        const list = document.getElementById('sk-structure');
        list.innerHTML = '';
        (skeleton.structure || []).forEach(s => {
            const li = document.createElement('li');
            li.innerText = s; list.appendChild(li);
        });

        // 把"当前爆款帖子的话题"定为后续要围绕的话题：
        // 已显式选过话题（如导入的热点）时优先沿用，否则用爆款本身的话题（骨架 one_sentence_summary）
        const skeletonTopic = (skeleton.topic || skeleton.rawSkillA?.one_sentence_summary || skeleton.summary || '').trim();
        const effectiveTopic = (lastUsedTopic && lastUsedTopic.trim()) || skeletonTopic;
        if (effectiveTopic) {
            lastUsedTopic = effectiveTopic;
            document.getElementById('custom-topic').value = effectiveTopic;
            const displayEl = document.getElementById('display-custom-topic');
            if (displayEl) displayEl.innerText = effectiveTopic;
        }

        // 在骨架分析旁标注：该话题将作为后续创作话题
        const topicLock = document.getElementById('viral-topic-lock');
        const topicLockText = document.getElementById('viral-topic-lock-text');
        if (topicLock && topicLockText) {
            if (effectiveTopic) {
                topicLockText.innerText = effectiveTopic;
                topicLock.classList.remove('hidden');
            } else {
                topicLock.classList.add('hidden');
            }
        }

        UIController.syncStep3Summary();
        // 默认不自动跳转 / 不自动生成，让用户看完骨架后自行点击「下一步」或先去挑热门话题
        if (options.autoAdvance === true) {
            UIController.goToStep(3);
        }
        if (options.autoGenerate === true) {
            setTimeout(() => {
                window.runFinalGeneration();
            }, 300);
        }
    },

    runFinalGeneration: async () => {
        if (!engine.accountStyleProfile) { alert('请先在第一步完成提取！'); UIController.switchStep(1); return; }
        // 爆款骨架与热点/自定义话题都不是必选，但至少要有一个
        const hasSkeleton = !!engine.viralSkeleton;
        let topic = document.getElementById('custom-topic').value.trim() || lastUsedTopic || '';
        if (!hasSkeleton && !topic) {
            alert('请至少选择一个内容来源：在第二步「提取爆款骨架」，或选择/输入一个热门话题（或自定义话题）。');
            UIController.switchStep(2);
            return;
        }
        // 只有爆款骨架、没有指定话题时，用爆款标题作为话题主体
        if (!topic && hasSkeleton) {
            topic = (engine.viralSkeleton.topic || engine.viralSkeleton.rawSkillA?.one_sentence_summary || engine.viralSkeleton.title || engine.viralSkeleton.summary || '围绕该爆款骨架的同主题选题');
            document.getElementById('custom-topic').value = topic;
        }
        if (!UIController.checkApiKeyConfig()) return;

        // Apply any user edits to the (editable) 公众号定位 field back into the profile
        const nicheEl = document.getElementById('display-target-niche');
        const nicheVal = nicheEl ? nicheEl.value.trim() : '';
        if (nicheVal && engine.accountStyleProfile) {
            engine.accountStyleProfile.positioning = nicheVal;
        }

        // Reveal generation workspace
        const workspace = document.getElementById('generation-workspace');
        if (workspace) {
            workspace.classList.remove('hidden');
            // Auto-scroll down to the freshly revealed 成品展示 area
            setTimeout(() => workspace.scrollIntoView({ behavior: 'smooth', block: 'start' }), 100);
        }

        const critiqueBox = document.getElementById('critique-box-wrapper');
        const critiqueList = document.getElementById('critique-list');
        const finalBox = document.getElementById('final-post-box');

        critiqueBox.classList.add('hidden');
        finalBox.innerHTML = `<div class="loading-state"><div class="spinner"></div><h4>AI 正在生成仿写初稿...</h4></div>`;
        document.getElementById('btn-copy-final').disabled = true;

        // Clear chat history and pre-fill welcome message
        UIController.initRefinementChat();

        if (ConfigManager.getActiveConfig().provider === 'mock') {
            if (viralMode === 'trending') {
                const detail = PromptLibrary.getMockTopicDetail(topic);
                const finalBody = `${detail.sampleTitle}\n\n${detail.sampleContent}\n\n（本文部分行文结构经由 AI 辅助创作生成，仅作分享）`;
                const mockCritiques = [
                    "文章内容排版可以更清爽，建议合理添加分段与留白以提升微信阅读体验。",
                    "建议在核心词句上加粗显示，并适当补充一些更符合您人设特色的语言修辞。",
                    "读者互动引入可以更亲切自然，方便拉近与读者的距离。"
                ];
                
                setTimeout(() => {
                    critiqueBox.classList.remove('hidden');
                    critiqueList.innerHTML = '';
                    mockCritiques.forEach((c, i) => {
                        setTimeout(() => {
                            const li = document.createElement('li'); li.innerText = c; critiqueList.appendChild(li);
                            setTimeout(() => li.classList.add('fixed'), 800);
                        }, i * 600);
                    });
                    setTimeout(() => {
                        UIController.typeText(finalBox, finalBody, 6, () => {
                            window.polishedPost = finalBody;
                            document.getElementById('btn-copy-final').disabled = false;
                            UIController.addChatMessage('ai', '✨ 热门话题文章已成功生成！已完全匹配您的账号风格特征。如果需要微调细节，请在下方直接输入指令（如“字数减半”、“语气加点幽默”等）进行调整。');
                        });
                    }, mockCritiques.length * 700 + 500);
                }, 1000);
            } else {
                const mockKey = `${selectedPresetViral || 'recipe'}_to_${selectedPresetAccount || 'career'}`;
                const mockData = PromptLibrary.getTransferPreset(mockKey);
                setTimeout(() => {
                    critiqueBox.classList.remove('hidden');
                    critiqueList.innerHTML = '';
                    mockData.critiques.forEach((c, i) => {
                        setTimeout(() => {
                            const li = document.createElement('li'); li.innerText = c.text; critiqueList.appendChild(li);
                            setTimeout(() => li.classList.add('fixed'), 800);
                        }, i * 600);
                    });
                    setTimeout(() => {
                        UIController.typeText(finalBox, mockData.final, 6, () => {
                            window.polishedPost = mockData.final;
                            document.getElementById('btn-copy-final').disabled = false;
                            UIController.addChatMessage('ai', '✨ 初版成品已成功生成！您可以阅读左侧的最终优化版。如果需要调整细节，请在下方直接输入指令（如“字数减半”、“语气多些吐槽风格”等）让我帮您修改。');
                        });
                    }, mockData.critiques.length * 700 + 500);
                }, 1000);
            }
        } else {
            try {
                const baseInsights = document.getElementById('custom-insights') ? document.getElementById('custom-insights').value.trim() : '';
                const hotContentEl = document.getElementById('display-hot-impact');
                const hotContent = hotContentEl ? hotContentEl.value.trim() : '';
                const insights = [baseInsights, hotContent ? `【热点内容】${hotContent}` : '']
                    .filter(Boolean).join('\n\n');
                const toneOverride = document.getElementById('override-tone').value.trim() || 'default';

                // Stage 1: Generate initial draft
                const draft = await engine.generateInitialDraft(topic, toneOverride, insights);
                
                // Stage 2: Self critique
                finalBox.innerHTML = `<div class="loading-state"><div class="spinner"></div><h4>正在运行 Agent 闭环自检反思...</h4></div>`;
                critiqueBox.classList.remove('hidden');
                critiqueList.innerHTML = '<li>Agent 正在以十维度特征与爆款骨架自检自纠中...</li>';
                const critiques = await engine.runSelfCritique(draft);

                critiqueList.innerHTML = '';
                critiques.forEach(c => {
                    const li = document.createElement('li'); li.innerText = c; critiqueList.appendChild(li);
                });

                // Stage 3: Polishing
                finalBox.innerHTML = `<div class="loading-state"><div class="spinner"></div><h4>正在结合反思意见进行成品润色...</h4></div>`;
                const final = await engine.polishDraft(draft, critiques, topic);

                // A rewrite is not proof that every critique was resolved.
                UIController.typeText(finalBox, final, 6, () => {
                    window.polishedPost = final;
                    document.getElementById('btn-copy-final').disabled = false;
                    const welcomeMsg = viralMode === 'trending'
                        ? '✨ 热门话题文章已成功生成！已融合您的风格指纹并完成了 Agent 自检反思优化。您可以直接复制左侧内容，或者在下方输入指令进行微调。'
                        : '✨ 初版成品已成功生成！已融合您的风格指纹与爆款骨架，并完成了 Agent 自检反思优化。您可以直接复制左侧内容，或者在下方输入指令进行微调。';
                    UIController.addChatMessage('ai', welcomeMsg);
                });
            } catch (e) {
                finalBox.innerHTML = `<div class="empty-state">❌<h4>生成出错</h4><p>${e.message}</p></div>`;
            }
        }
    },

    initRefinementChat: () => {
        const history = document.getElementById('refinement-chat-history');
        if (!history) return;
        history.innerHTML = '';
        UIController.addChatMessage('system', '智能微调系统已启动。您可以与 AI 助理交互以精修生成的推文。');
    },

    addChatMessage: (sender, message) => {
        const history = document.getElementById('refinement-chat-history');
        if (!history) return;

        // Remove any loading bubbles first
        const oldLoader = history.querySelector('.loading-bubble');
        if (oldLoader) oldLoader.remove();

        const bubble = document.createElement('div');
        bubble.className = `chat-bubble ${sender}`;
        
        const timeStr = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        
        if (sender === 'system') {
            bubble.innerHTML = `<span>⚙️ ${UIController.escapeHtml(message)}</span>`;
        } else {
            const formatted = UIController.escapeHtml(message).replace(/\n/g, '<br>');
            bubble.innerHTML = `<div>${formatted}</div><span class="time">${timeStr}</span>`;
        }

        history.appendChild(bubble);
        history.scrollTop = history.scrollHeight;
    },

    showChatLoading: () => {
        const history = document.getElementById('refinement-chat-history');
        if (!history) return;
        
        // Remove any existing loaders
        const oldLoader = history.querySelector('.loading-bubble');
        if (oldLoader) oldLoader.remove();

        const bubble = document.createElement('div');
        bubble.className = 'chat-bubble ai loading-bubble';
        bubble.innerHTML = `<div class="chat-spinner"></div><span>AI 正在调整内容...</span>`;
        history.appendChild(bubble);
        history.scrollTop = history.scrollHeight;
    },

    sendRefinementPrompt: async () => {
        if (!UIController.checkApiKeyConfig()) return;
        const inputEl = document.getElementById('refinement-input');
        if (!inputEl) return;

        const prompt = inputEl.value.trim();
        if (!prompt) return;

        // Display user message
        UIController.addChatMessage('user', prompt);
        inputEl.value = '';

        // Show chat loading bubble
        UIController.showChatLoading();

        const currentDraft = window.polishedPost || '';
        const topic = document.getElementById('custom-topic').value.trim() || '未指定话题';
        const finalBox = document.getElementById('final-post-box');

        if (ConfigManager.getActiveConfig().provider === 'mock') {
            setTimeout(() => {
                const mockRefinementResponses = [
                    "已经帮您微调了！我增加了更多语气助词和Emoji表情符号点缀，使排版阅读体验更生动活泼。",
                    "好的，已按照您的要求缩短了篇幅，精简了背景叙述，直接切入核心干货步骤，字数控制在原版的一半左右。",
                    "已微调！我强化了文中的金句高亮，并让开头的问题引入更具悬念和情感张力，更契合您的风格定位。"
                ];
                const selectedResp = mockRefinementResponses[Math.floor(Math.random() * mockRefinementResponses.length)];
                
                // Update final post draft
                const simulatedNewDraft = `${currentDraft}\n\n[已微调：${prompt}]\n- 这是基于微调指令所做出的内容调整。`;
                window.polishedPost = simulatedNewDraft;
                
                // Type refined text
                UIController.typeText(finalBox, simulatedNewDraft, 6, () => {
                    UIController.addChatMessage('ai', `✅ 微调已完成！${selectedResp}`);
                });
            }, 1200);
        } else {
            try {
                const refinedDraft = await engine.refineDraft(currentDraft, prompt, topic, {
                    remember: document.getElementById('remember-refinement')?.checked || false
                });
                window.polishedPost = refinedDraft;
                
                // Type refined text
                UIController.typeText(finalBox, refinedDraft, 6, () => {
                    UIController.addChatMessage('ai', '✅ 内容已根据您的指令微调更新！您可以在左侧查看最新成品并复制。');
                });
            } catch (e) {
                // Remove loading bubble
                const history = document.getElementById('refinement-chat-history');
                const oldLoader = history ? history.querySelector('.loading-bubble') : null;
                if (oldLoader) oldLoader.remove();
                
                UIController.addChatMessage('ai', `❌ 微调失败了：${e.message}`);
            }
        }
    },

    saveCurrentProfile: async (isAuto = false) => {
        const profile = engine.accountStyleProfile;
        if (!profile) {
            if (!isAuto) alert('没有检测到已生成的风格画像！');
            return;
        }

        if (profile.alreadySavedOnServer && profile.filename) {
            if (!isAuto) {
                alert(`分析报告已保存到项目 style_extraction 目录下：\n${profile.filename}.json`);
            }
            UIController.renderSavedProfilesList();
            return;
        }

        const dateStr = new Date().toISOString().split('T')[0];
        let accountName = '';
        let platformName = '';

        const platformVal = document.getElementById('acc-platform')?.value || 'wechat';
        const platformMap = { wechat: '微信公众号', xiaohongshu: '小红书', zhihu: '知乎' };
        let link = '';
        if (platformVal === 'xiaohongshu') {
            link = document.getElementById('skill-a-creator-url')?.value.trim()
                || document.getElementById('skill-a-target-domain')?.value.trim() || '';
        } else if (platformVal === 'zhihu') {
            link = document.getElementById('acc-search-name-zhihu')?.value.trim() || '';
        } else {
            link = document.getElementById('acc-search-name')?.value.trim() || '';
        }

        if (link) {
            // 通过链接 / 账号名分析
            platformName = platformMap[platformVal] || platformVal;
            accountName = UIController.getProfileReportAccountName(profile, link);
        } else {
            // 通过代表帖子分析
            accountName = UIController.getProfileReportAccountName(
                profile,
                document.getElementById('acc-niche')?.value.trim()
            );
            platformName = '手动导入';
        }

        const name = `${accountName}-${platformName}-${dateStr}`;

        const profileObj = {
            id: profile.id || 'profile-' + Date.now(),
            name: name,
            niche: document.getElementById('acc-niche')?.value.trim() || profile.positioning || profile.account_positioning || '',
            posts: document.getElementById('acc-posts')?.value.trim() || '',
            searchName: accountName,
            platform: link ? platformVal : 'manual',
            articles: profile.articles || [],
            profile: profile
        };

        try {
            const saved = await ProfileManager.saveProfile(profileObj);
            profile.id = saved.id;
            profile.filename = saved.filename;
            profile.alreadySavedOnServer = !!saved.savedOnServer;
            
            if (!isAuto) {
                if (saved.savedOnServer && saved.filename) {
                    alert(`分析报告已保存到项目 style_extraction 目录下：\n${saved.filename}.json`);
                } else {
                    alert('后端保存接口没有返回有效文件名，报告仅暂存到浏览器本地缓存。请检查本地服务是否正常运行。');
                }
            }
            UIController.renderSavedProfilesList();
        } catch (e) {
            console.error('Failed to save profile:', e);
            if (!isAuto) alert(`保存失败: ${e.message}`);
        }
    },

    getProfileReportAccountName: (profile, fallback = '') => {
        const clean = (value) => (typeof value === 'string' ? value.trim() : '');
        const candidates = [
            clean(profile?.searchName),
            clean(profile?.niche),
            clean(profile?.name)?.split('-')[0],
            clean(profile?.account_name),
            clean(profile?.author),
            clean(profile?.positioning),
            clean(profile?.account_positioning),
            clean(fallback)
        ].filter(Boolean);

        let name = candidates.find(item => item && !/^https?:\/\//i.test(item)) || candidates[0] || '未命名';
        if (/^https?:\/\//i.test(name)) {
            try {
                const url = new URL(name);
                const parts = url.pathname.split('/').filter(Boolean);
                name = parts[parts.length - 1] || url.hostname.replace(/^www\./, '') || '未命名';
            } catch (e) {
                name = name.replace(/^https?:\/\//i, '').split(/[/?#]/)[0] || '未命名';
            }
        }
        return name.slice(0, 40) || '未命名';
    },

    loadSavedProfile: async (id) => {
        try {
            const profileObj = await ProfileManager.getProfileById(id);
            if (!profileObj) {
                alert('未找到该报告！');
                return;
            }

            if (profileObj.posts) {
                document.getElementById('acc-posts').value = profileObj.posts;
                document.getElementById('acc-niche').value = profileObj.niche;
                const savedPlatform = profileObj.platform && profileObj.platform !== 'manual' ? profileObj.platform : 'wechat';
                document.getElementById('acc-platform').value = savedPlatform;
                UIController.toggleInputMode('account');
                UIController.toggleAccountPlatform(savedPlatform);
            } else if (profileObj.searchName) {
                const savedPlatform = profileObj.platform || 'wechat';
                document.getElementById('acc-platform').value = savedPlatform;
                if (savedPlatform === 'xiaohongshu') {
                    document.getElementById('skill-a-creator-url').value = profileObj.searchName;
                } else if (savedPlatform === 'zhihu') {
                    const zhihuInput = document.getElementById('acc-search-name-zhihu');
                    if (zhihuInput) zhihuInput.value = profileObj.searchName;
                } else {
                    document.getElementById('acc-search-name').value = profileObj.searchName;
                }
                UIController.toggleInputMode('account');
                UIController.toggleAccountPlatform(savedPlatform);
            }

            // Tag already saved status to prevent auto-save loop
            profileObj.profile.alreadySavedOnServer = true;
            profileObj.profile.id = profileObj.id;
            profileObj.profile.accountId = profileObj.accountId || profileObj.profile.accountId || profileObj.id;
            profileObj.profile.name = profileObj.name;
            profileObj.profile.filename = profileObj.filename;
            profileObj.profile.articles = profileObj.articles || [];

            engine.setAccountStyleProfile(profileObj.profile);
            UIController.displayStyleResults();
            alert(`已载入报告: ${profileObj.name}`);
        } catch (e) {
            console.error('Failed to load profile:', e);
            alert(`载入失败: ${e.message}`);
        }
    },

    deleteSavedProfile: async (id, event) => {
        if (event) {
            event.stopPropagation();
        }
        
        const profileObj = await ProfileManager.getProfileById(id);
        if (!profileObj) return;

        if (!confirm(`确认要删除报告 "${profileObj.name}" 吗？此操作将同时从本地磁盘中删除。`)) {
            return;
        }

        try {
            await ProfileManager.deleteProfile(id);
            alert('报告已成功删除。');
            UIController.renderSavedProfilesList();
        } catch (e) {
            console.error('Failed to delete profile:', e);
            alert(`删除失败: ${e.message}`);
        }
    },

    renderSavedProfilesList: async () => {
        const container = document.getElementById('saved-profiles-list');
        if (!container) return;

        container.innerHTML = '<div class="loading-state-mini" style="text-align:center;padding:20px;font-size:12px;color:var(--color-text-muted);"><div class="spinner" style="width:20px;height:20px;margin:0 auto 10px auto;"></div>正在读取报告列表...</div>';

        try {
            const list = await ProfileManager.getAllProfiles();
            if (list.length === 0) {
                container.innerHTML = `
                    <div class="empty-state">
                        <p>暂无保存的分析报告</p>
                    </div>`;
                return;
            }

            container.innerHTML = '';
            list.forEach(p => {
                const item = document.createElement('div');
                item.className = 'saved-profile-item';
                item.onclick = () => UIController.loadSavedProfile(p.id);

                const dateStr = p.updatedAt ? new Date(p.updatedAt).toLocaleString('zh-CN', { hour12: false }) : '未知时间';

                item.innerHTML = `
                    <div class="saved-profile-info">
                        <h5>${UIController.escapeHtml(p.name)}</h5>
                        <span>定位: ${UIController.escapeHtml(p.niche || '未指定')} | 保存时间: ${dateStr}</span>
                    </div>
                    <div class="saved-profile-actions">
                        <button type="button" class="btn-delete-profile" title="删除报告" onclick="deleteSavedProfile('${p.id}', event)">
                            🗑️
                        </button>
                    </div>
                `;
                container.appendChild(item);
            });
        } catch (e) {
            console.error('Failed to list profiles:', e);
            container.innerHTML = `
                <div class="empty-state" style="color:var(--color-danger)">
                    <p>读取报告失败: ${e.message}</p>
                </div>`;
        }
    },

    syncLocalStorageToServer: async () => {
        const savedList = localStorage.getItem('xtrans_saved_profiles_list');
        if (!savedList) return;

        try {
            const localProfiles = JSON.parse(savedList);
            if (!Array.isArray(localProfiles) || localProfiles.length === 0) return;

            const serverProfiles = await ProfileManager.getAllProfiles();
            const serverIds = new Set(serverProfiles.map(p => p.id));

            for (const profile of localProfiles) {
                if (!serverIds.has(profile.id)) {
                    console.log(`Syncing profile "${profile.name}" to server...`);
                    try {
                        await fetch('/api/save-profile', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(profile)
                        });
                    } catch (err) {
                        console.warn(`Failed to sync profile ${profile.id} to server`, err);
                    }
                }
            }
        } catch (e) {
            console.warn('LocalStorage sync to server failed', e);
        }
    },

    copyFinalPost: () => {
        if (!window.polishedPost) return;
        navigator.clipboard.writeText(window.polishedPost).then(() => alert('已复制！')).catch(e => console.error(e));
    },

    toggleResultTab: (tabName) => {
        const profileBtn = document.getElementById('btn-tab-profile');
        const articlesBtn = document.getElementById('btn-tab-articles');
        const profileContent = document.getElementById('result-tab-content-profile');
        const articlesContent = document.getElementById('result-tab-content-articles');
        
        if (tabName === 'profile') {
            if (profileBtn) profileBtn.classList.add('active');
            if (articlesBtn) articlesBtn.classList.remove('active');
            if (profileContent) profileContent.classList.remove('hidden');
            if (articlesContent) articlesContent.classList.add('hidden');
        } else if (tabName === 'articles') {
            if (profileBtn) profileBtn.classList.remove('active');
            if (articlesBtn) articlesBtn.classList.add('active');
            if (profileContent) profileContent.classList.add('hidden');
            if (articlesContent) articlesContent.classList.remove('hidden');
        }
    },

    toggleArticleExpand: (idx) => {
        const body = document.getElementById(`article-body-${idx}`);
        const icon = document.getElementById(`article-toggle-icon-${idx}`);
        if (!body || !icon) return;
        if (body.classList.contains('hidden')) {
            body.classList.remove('hidden');
            icon.innerText = '▲';
            icon.style.transform = 'rotate(180deg)';
        } else {
            body.classList.add('hidden');
            icon.innerText = '▼';
            icon.style.transform = 'rotate(0deg)';
        }
    },

    copyArticleText: (idx) => {
        const profile = engine.accountStyleProfile;
        if (!profile || !profile.articles || !profile.articles[idx]) return;
        const text = profile.articles[idx].content;
        navigator.clipboard.writeText(text).then(() => {
            alert('文章正文已复制到剪贴板！');
        }).catch(err => {
            console.error('Failed to copy text:', err);
            alert('复制失败，请手动选择复制。');
        });
    },

    escapeHtml: (unsafe) => {
        if (!unsafe) return '';
        return unsafe
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }
};
