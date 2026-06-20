import { ConfigManager } from '../core/ConfigManager.js';
import { PromptLibrary } from '../data/PromptLibrary.js';
import { ProfileManager } from '../core/ProfileManager.js';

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
        UIController.updateProviderStatusText();
        UIController.renderConfigsList();
        UIController.selectConfig(ConfigManager.getActiveConfig().id);

        // Export needed functions to window for HTML inline onclick
        window.switchStep = UIController.switchStep;
        window.goToStep = UIController.goToStep;
        window.toggleInputMode = UIController.toggleInputMode;
        window.loadAccountPreset = UIController.loadAccountPreset;
        window.setSearchNichePreset = UIController.setSearchNichePreset;
        window.handleStyleAction = UIController.handleStyleAction;
        window.loadViralPreset = UIController.loadViralPreset;
        window.analyzeViralSkeleton = UIController.analyzeViralSkeleton;
        window.runFinalGeneration = UIController.runFinalGeneration;
        window.copyFinalPost = UIController.copyFinalPost;
        window.closeSettingsModal = UIController.closeSettingsModal;
        window.createNewConfig = UIController.createNewConfig;
        window.onProviderChange = UIController.onProviderChange;
        window.togglePasswordVisibility = UIController.togglePasswordVisibility;
        window.deleteConfig = UIController.deleteConfig;
        window.saveActiveConfig = UIController.saveActiveConfig;
        window.hideToast = UIController.hideToast;
        window.toggleViralMode = UIController.toggleViralMode;
        window.selectTrendingTopic = UIController.selectTrendingTopic;
        window.searchTrendingTopic = UIController.searchTrendingTopic;
        window.importSearchedTopicToAnalyze = UIController.importSearchedTopicToAnalyze;
        window.saveCurrentProfile = UIController.saveCurrentProfile;
        window.loadSavedProfile = UIController.loadSavedProfile;
        window.deleteSavedProfile = UIController.deleteSavedProfile;
        window.sendRefinementPrompt = UIController.sendRefinementPrompt;
        window.directGenerateFromTopic = UIController.directGenerateFromTopic;
        window.addSearchLog = UIController.addSearchLog;
        window.toggleResultTab = UIController.toggleResultTab;
        window.toggleArticleExpand = UIController.toggleArticleExpand;
        window.copyArticleText = UIController.copyArticleText;
        window.runSkillA = UIController.runSkillA;
        window.runSkillAPostTrends = UIController.runSkillAPostTrends;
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
        if (config.id === 'mock-config') {
            deleteBtn.disabled = true;
            deleteBtn.style.opacity = '0.4';
        } else {
            deleteBtn.disabled = false;
            deleteBtn.style.opacity = '1';
        }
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

        if (provider === 'mock') {
            groupKey.classList.add('hidden');
            groupUrl.classList.add('hidden');
            groupModel.classList.add('hidden');
        } else {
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
        if (active.provider === 'mock') {
            txt.innerText = 'Local Simulator (无需 API Key)';
        } else {
            const provMap = { gemini: 'Google Gemini', openai: 'OpenAI (ChatGPT)', anthropic: 'Anthropic (Claude)', deepseek: 'DeepSeek', custom: 'Custom OpenAI' };
            txt.innerText = `${active.name} [${provMap[active.provider]}] (${active.modelName || '默认模型'})`;
        }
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
            document.getElementById('viral-title').value = data.title;
            document.getElementById('viral-content').value = data.content;
        }
    },

    // Removed loadStep3RecommendedTopics as Step 3 topics are now directly inherited from Step 2

    syncStep3Summary: () => {
        const profile = engine.accountStyleProfile;
        const skeleton = engine.viralSkeleton;
        document.getElementById('summary-persona').innerText = profile ? profile.persona : '未提取';

        let skeletonText = '未提取';
        if (viralMode === 'trending') {
            skeletonText = '不套用骨架 (直接生成)';
        } else if (skeleton) {
            skeletonText = `解构自: ${selectedPresetViral || '自定义爆款'}`;
        }
        document.getElementById('summary-skeleton').innerText = skeletonText;
        document.getElementById('summary-topic').innerText = document.getElementById('custom-topic').value || '未指定';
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
        const btnManual = document.getElementById('tab-mode-manual');
        const btnSearch = document.getElementById('tab-mode-search');
        const btnSaved = document.getElementById('tab-mode-saved');
        const fieldsManual = document.getElementById('fields-mode-manual');
        const fieldsSearch = document.getElementById('fields-mode-search');
        const fieldsSaved = document.getElementById('fields-mode-saved');
        const btnAnalyze = document.getElementById('btn-analyze-style');

        document.getElementById('search-logs-box').classList.add('hidden');

        // Reset active tab button classes
        btnManual.classList.remove('active');
        btnSearch.classList.remove('active');
        if (btnSaved) btnSaved.classList.remove('active');

        // Hide all fields
        fieldsManual.classList.add('hidden');
        fieldsSearch.classList.add('hidden');
        if (fieldsSaved) fieldsSaved.classList.add('hidden');

        if (mode === 'manual') {
            btnManual.classList.add('active');
            fieldsManual.classList.remove('hidden');
            if (btnAnalyze) {
                btnAnalyze.classList.remove('hidden');
                const btnIcon = document.getElementById('btn-analyze-icon');
                const btnText = document.getElementById('btn-analyze-text');
                if (btnIcon) btnIcon.innerText = '✨';
                if (btnText) btnText.innerText = '提取风格指纹';
            }
        } else if (mode === 'search') {
            btnSearch.classList.add('active');
            fieldsSearch.classList.remove('hidden');
            if (btnAnalyze) {
                btnAnalyze.classList.remove('hidden');
                const btnIcon = document.getElementById('btn-analyze-icon');
                const btnText = document.getElementById('btn-analyze-text');
                if (btnIcon) btnIcon.innerText = '🔍';
                if (btnText) btnText.innerText = '搜索并提取风格指纹';
            }
        } else if (mode === 'saved') {
            if (btnSaved) btnSaved.classList.add('active');
            if (fieldsSaved) fieldsSaved.classList.remove('hidden');
            if (btnAnalyze) btnAnalyze.classList.add('hidden');
            UIController.renderSavedProfilesList();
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
        const accountPreviewBox = document.getElementById('skill-a-account-preview');

        const payload = {
            creatorUrl: document.getElementById('skill-a-creator-url').value.trim(),
            manualHistory: document.getElementById('skill-a-manual-history').value.trim(),
            targetDomain: document.getElementById('skill-a-target-domain').value.trim(),
            desiredTone: document.getElementById('skill-a-desired-tone').value.trim(),
            creatorSampleCount: 2
        };

        if (!payload.creatorUrl && !payload.manualHistory) {
            alert('请填写账号主页链接，或粘贴 1-3 篇账号样本。');
            return;
        }

        try {
            if (runBtn) runBtn.disabled = true;
            if (sourceBox) sourceBox.classList.add('hidden');
            if (accountPreviewBox) accountPreviewBox.classList.add('hidden');
            if (logsBox) {
                logsBox.classList.remove('hidden');
                logsBox.innerHTML = '';
            }
            if (statusBox) {
                statusBox.classList.remove('hidden');
                statusBox.innerHTML = `
                    <div class="skill-a-success">
                        正在运行 Skill A 第一步：提取账号信息与风格指纹...
                    </div>`;
            }

            const result = await engine.extractSkillAAccount(payload);
            lastSkillAResult = result;
            selectedPresetAccount = '';

            document.getElementById('acc-niche').value = payload.targetDomain || '';
            document.getElementById('acc-posts').value = result.cleanInputs?.user_history_clean || payload.manualHistory || '';

            UIController.displayStyleResults({ autoAdvance: false, skipRecommendedTopics: true, autoSave: false });
            UIController.renderSkillAAccountResult(result);
            document.getElementById('nav-step2').classList.remove('disabled');

            if (statusBox) {
                statusBox.innerHTML = `
                    <div class="skill-a-success">
                        <strong>账号信息提取完成。</strong>
                        已把账号画像写入主工作流。请进入第二步提取小红书帖子与强相关热点。
                        <div class="skill-a-status-actions">
                            <button type="button" class="btn btn-secondary btn-sm" onclick="goToStep(2)">查看第二步：热点与小红书帖子结构</button>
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
        UIController.renderSkillATrendInsights(result);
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

    runSkillAPostTrends: async () => {
        if (!UIController.checkApiKeyConfig()) return;

        const runBtn = document.getElementById('btn-run-post-trends');
        const statusBox = document.getElementById('skill-a-step2-status');
        const logsBox = document.getElementById('skill-a-step2-logs');
        const sourceBox = document.getElementById('skill-a-step2-source-summary');
        const trendsBox = document.getElementById('skill-a-trend-insights');
        const previewBox = document.getElementById('skill-a-post-preview');
        const topicsBox = document.getElementById('skill-a-topic-options');

        const payload = {
            viralUrl: document.getElementById('skill-a-viral-url').value.trim(),
            manualViralText: document.getElementById('skill-a-manual-viral').value.trim(),
            manualHistory: document.getElementById('acc-posts').value.trim() || document.getElementById('skill-a-manual-history').value.trim(),
            targetDomain: document.getElementById('skill-a-target-domain').value.trim() || document.getElementById('acc-niche').value.trim(),
            desiredTone: document.getElementById('skill-a-desired-tone').value.trim(),
            manualTrends: document.getElementById('skill-a-manual-trends')?.value.trim() || '',
            runTrendradar: document.getElementById('skill-a-run-trendradar').checked,
            fetchComments: document.getElementById('skill-a-fetch-comments').checked,
            commentLimit: 10,
            persona: lastSkillAResult?.persona || engine.accountStyleProfile?.rawSkillA || null,
        };

        if (!payload.viralUrl && !payload.manualViralText) {
            alert('请填写小红书仿写帖子链接，或粘贴帖子正文。');
            return;
        }

        try {
            if (runBtn) runBtn.disabled = true;
            [sourceBox, trendsBox, previewBox, topicsBox].forEach(el => el && el.classList.add('hidden'));
            if (logsBox) {
                logsBox.classList.remove('hidden');
                logsBox.innerHTML = '';
            }
            if (statusBox) {
                statusBox.classList.remove('hidden');
                statusBox.innerHTML = '<div class="skill-a-success">正在运行 Skill A 第二步：提取小红书帖子、筛选目标赛道强相关热点...</div>';
            }

            const result = await engine.extractSkillAPostAndTrends(payload);
            lastSkillAResult = {
                ...(lastSkillAResult || {}),
                ...result,
                persona: lastSkillAResult?.persona || null,
                profileForWorkflow: lastSkillAResult?.profileForWorkflow || null,
            };
            selectedPresetViral = '';
            viralMode = 'manual';

            document.getElementById('viral-title').value = 'Skill A 自动提取小红书帖子';
            document.getElementById('viral-content').value = result.cleanInputs?.viral_text_clean || payload.manualViralText || '';

            UIController.renderSkillAPostTrendResult(result);
            UIController.displayViralResults({ autoAdvance: false, autoGenerate: false });
            document.getElementById('nav-step3').classList.remove('disabled');

            if (statusBox) {
                const strongCount = (result.trendInsights?.recommended_items || []).length;
                statusBox.innerHTML = `
                    <div class="skill-a-success">
                        <strong>第二步提取完成。</strong>
                        已显示小红书帖子正文、爆款骨架和 ${strongCount} 条高/中相关热点；可继续选择下方迁移方向或进入第三步。
                    </div>`;
            }
        } catch (e) {
            if (statusBox) {
                statusBox.innerHTML = `<div class="skill-a-error">第二步提取失败：${UIController.escapeHtml(e.message)}</div>`;
            }
        } finally {
            if (runBtn) runBtn.disabled = false;
        }
    },

    renderSkillAAccountResult: (result) => {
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
        UIController.renderSkillASourceSummary(result, 'skill-a-source-summary');
        UIController.renderSkillAAccountPreview(result);
    },

    renderSkillAPostTrendResult: (result) => {
        const logsBox = document.getElementById('skill-a-step2-logs');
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

        UIController.renderSkillASourceSummary(result, 'skill-a-step2-source-summary');
        UIController.renderSkillAPostPreview(result);
        UIController.renderSkillATrendInsights(result);
        UIController.applySkillARecommendedTrend(result);

        const container = document.getElementById('skill-a-topic-options');
        if (!container) return;
        const topics = result.topicOptions || [];
        container.classList.remove('hidden');
        if (!topics.length) {
            container.innerHTML = '<div class="empty-state-mini"><p>已完成帖子和热点提取。当前没有返回可选迁移方向，可直接进入第三步手动生成。</p></div>';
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

    renderSkillASourceSummary: (result, boxId = 'skill-a-source-summary') => {
        const box = document.getElementById(boxId);
        if (!box) return;
        const sourceInfo = result.sourceMeta?.sourceInfo || {};
        const viral = sourceInfo.viral || {};
        const creator = sourceInfo.creator || {};
        const trends = sourceInfo.trends || {};

        const viralModeMap = {
            mediacrawler: 'MediaCrawler 成功提取爆款笔记',
            mediacrawler_cache: 'MediaCrawler 本次失败，命中同笔记缓存',
            visible_note_page: '帖子页面可见文本兜底提取',
            manual: '使用手动爆款文本',
            fallback: '爆款抓取失败，使用兜底文本'
        };
        const creatorModeMap = {
            mediacrawler_profile: 'MediaCrawler 从账号主页少量提取样本',
            profile_post_details: '账号主页帖子正文提取',
            profile_hot_titles: '账号主页热门标题提取',
            profile_body_failed: '账号主页正文提取失败，未使用标题兜底',
            visible_note_pages: '帖子页面可见文本兜底提取',
            profile_visible_text: '账号主页可见文本兜底提取',
            manual: '使用手动账号样本',
            fallback: '账号主页抓取失败，使用手动样本'
        };
        const flowNotes = [];
        if (creator.mode || result.profileForWorkflow) {
            flowNotes.push('账号样本 → 风格指纹 → 第三步人设、语气、段落节奏');
        }
        if (viral.mode || result.skeletonForWorkflow) {
            flowNotes.push('爆款帖子 → 传播骨架 → 第三步 Hook、情绪曲线、正文结构');
        }
        if (trends.displayCount || result.trendInsights?.items?.length) {
            flowNotes.push('相关热点 → 迁移方向 → 第三步选题背景与案例素材');
        }

        box.classList.remove('hidden');
        box.innerHTML = `
            <div class="skill-a-section-title">提取来源摘要</div>
            <div class="skill-a-source-grid">
                <div class="skill-a-source-item">
                    <b>爆款帖子</b>
                    <span>${UIController.escapeHtml(viralModeMap[viral.mode] || viral.mode || '未记录')}</span>
                    <small>文本长度：${Number(viral.contentLength || 0)} 字；一级评论：${viral.commentEnabled ? `${Number(viral.commentCount || 0)} 条` : '未抓取'}</small>
                </div>
                <div class="skill-a-source-item">
                    <b>目标账号</b>
                    <span>${UIController.escapeHtml(creatorModeMap[creator.mode] || creator.mode || '未记录')}</span>
                    <small>样本数：${Number(creator.sampleCount || 0)} 篇；正文：${Number(creator.detailCount || 0)} 篇；文本长度：${Number(creator.contentLength || 0)} 字</small>
                </div>
                <div class="skill-a-source-item">
                    <b>热点弹药</b>
                    <span>TrendRadar + 网页搜索/API 自动兜底筛选</span>
                    <small>候选：${Number(trends.candidateCount || 0)} 条；网页：${Number(trends.webCandidateCount || 0)} 条；API：${Number(trends.apiCandidateCount || 0)} 条；备用：${Number(trends.domainFallbackCount || 0)} 条；展示：${Number(trends.displayCount || 0)} 条；推荐：${Number(trends.recommendedCount || 0)} 条</small>
                </div>
            </div>
            ${flowNotes.length ? `<div class="skill-a-flow-note">${flowNotes.map(note => `<span>${UIController.escapeHtml(note)}</span>`).join('')}</div>` : ''}
        `;
    },

    parseSkillAAccountSamples: (rawText) => {
        const text = String(rawText || '').trim();
        if (!text) return [];
        const chunks = text
            .split(/(?=【账号主页(?:帖子|热门|可见)样本\d+[^】]*】)/g)
            .map(x => x.trim())
            .filter(Boolean);
        const sourceChunks = chunks.length ? chunks : [text];

        return sourceChunks.map((chunk, index) => {
            const labelMatch = chunk.match(/^【账号主页(?:帖子|热门|可见)样本\d+[^】]*】/);
            const titleMatch = chunk.match(/【账号帖子标题】([^\n]+)/);
            const bodyMatch = chunk.match(/【账号帖子正文】([\s\S]*)/);
            let fallbackLines = chunk
                .replace(/^【账号主页(?:帖子|热门|可见)样本\d+[^】]*】\s*/, '')
                .split('\n')
                .map(line => line.trim())
                .filter(Boolean);
            fallbackLines = fallbackLines.filter(line => !/^【账号帖子(?:标题|正文)】$/.test(line));

            const title = titleMatch
                ? titleMatch[1].trim()
                : (fallbackLines.find(line => !line.startsWith('【')) || `账号样本 ${index + 1}`);
            const body = bodyMatch
                ? bodyMatch[1].trim()
                : fallbackLines.filter(line => line !== title && !line.startsWith('【账号帖子标题】')).join('\n').trim();

            return {
                label: labelMatch ? labelMatch[0].replace(/[【】]/g, '') : `账号样本 ${index + 1}`,
                title,
                body
            };
        });
    },

    renderSkillAAccountSamples: (text) => {
        const samples = UIController.parseSkillAAccountSamples(text);
        if (!samples.length) {
            return '<pre>未读取到账号样本文字。请检查登录态，或在兜底文本里粘贴 1-3 篇代表作。</pre>';
        }
        return `
            <div class="skill-a-account-samples">
                ${samples.map(sample => `
                    <article class="skill-a-account-sample">
                        <small>${UIController.escapeHtml(sample.label)}</small>
                        <strong>${UIController.escapeHtml(sample.title || '未识别标题')}</strong>
                        <pre>${UIController.escapeHtml(sample.body || '未识别正文，可能只提取到主页标题。')}</pre>
                    </article>
                `).join('')}
            </div>
        `;
    },

    renderSkillAAccountPreview: (result) => {
        const box = document.getElementById('skill-a-account-preview');
        if (!box) return;
        const text = result.cleanInputs?.user_history_clean || '';
        const persona = result.persona || {};
        box.classList.remove('hidden');
        box.innerHTML = `
            <div class="skill-a-section-title">账号信息提取内容</div>
            <div class="skill-a-preview-grid">
                <div class="skill-a-preview-block">
                    <b>账号样本标题与正文</b>
                    ${UIController.renderSkillAAccountSamples(text)}
                </div>
                <div class="skill-a-preview-block">
                    <b>风格指纹摘要</b>
                    <p><strong>定位：</strong>${UIController.escapeHtml(persona.positioning || persona.domain || '-')}</p>
                    <p><strong>语气：</strong>${UIController.escapeHtml(persona.tone || '-')}</p>
                    <p><strong>标题习惯：</strong>${UIController.escapeHtml((persona.structure_fingerprint?.title_patterns || []).join('；') || '-')}</p>
                    <p><strong>正文节奏：</strong>${UIController.escapeHtml(persona.structure_fingerprint?.paragraph_rhythm || '-')}</p>
                </div>
            </div>
        `;
    },

    renderSkillAPostPreview: (result) => {
        const box = document.getElementById('skill-a-post-preview');
        if (!box) return;
        const text = result.cleanInputs?.viral_text_clean || '';
        const comments = result.cleanInputs?.viral_comments_clean || '';
        const skeleton = result.viralSkeleton || {};
        box.classList.remove('hidden');
        box.innerHTML = `
            <div class="skill-a-section-title">小红书帖子提取内容</div>
            <div class="skill-a-preview-grid">
                <div class="skill-a-preview-block">
                    <b>帖子正文</b>
                    <pre>${UIController.escapeHtml(text || '未读取到帖子正文。')}</pre>
                </div>
                <div class="skill-a-preview-block">
                    <b>结构拆解</b>
                    <p><strong>Hook：</strong>${UIController.escapeHtml(skeleton.hook || '-')}</p>
                    <p><strong>核心冲突：</strong>${UIController.escapeHtml(skeleton.core_conflict || '-')}</p>
                    <p><strong>爆款公式：</strong>${UIController.escapeHtml(skeleton.reusable_formula || '-')}</p>
                    <p><strong>互动引导：</strong>${UIController.escapeHtml(skeleton.call_to_action || '-')}</p>
                </div>
                ${comments ? `<div class="skill-a-preview-block"><b>少量评论反馈</b><pre>${UIController.escapeHtml(comments)}</pre></div>` : ''}
            </div>
        `;
    },

    renderSkillATrendInsights: (result) => {
        const box = document.getElementById('skill-a-trend-insights');
        if (!box) return;
        const items = result.trendInsights?.items || [];
        box.classList.remove('hidden');

        if (!items.length) {
            const candidateCount = Number(result.trendInsights?.candidate_count || 0);
            const webCount = Number(result.trendInsights?.web_candidate_count || 0);
            const apiCount = Number(result.trendInsights?.api_candidate_count || 0);
            const fallbackCount = Number(result.trendInsights?.domain_fallback_count || 0);
            box.innerHTML = `
                <div class="skill-a-section-title">相关热点筛选</div>
                <div class="empty-state-mini"><p>已检查 ${candidateCount} 条 TrendRadar/网页/API/备用话题候选，其中网页候选 ${webCount} 条、API 候选 ${apiCount} 条、备用话题 ${fallbackCount} 条；没有筛到强相关热点。本次生成会避免硬蹭热点。</p></div>`;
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
                        ${item.query ? `<div class="skill-a-trend-query">搜索词：${UIController.escapeHtml(item.query)}</div>` : ''}
                        ${item.snippet ? `<p>${UIController.escapeHtml(item.snippet)}</p>` : ''}
                        <p>${UIController.escapeHtml(item.reason || '')}</p>
                        <small>${UIController.escapeHtml(item.usageSuggestion || '')}</small>
                        ${item.url ? `<a href="${UIController.escapeHtml(item.url)}" target="_blank" rel="noopener noreferrer">查看来源</a>` : ''}
                    </div>
                `).join('')}
            </div>
        `;
    },

    applySkillARecommendedTrend: (result) => {
        const trend = result.trendInsights?.recommended_items?.[0];
        if (!trend) return;
        const hotImpactDisplay = document.getElementById('display-hot-impact');
        if (hotImpactDisplay) {
            hotImpactDisplay.innerText = `已选入最相关热点：“${trend.title}”。后续生成会把它作为开头钩子、现实背景或案例引子，但不强行改写成新闻解读。`;
        }
        const insightsEl = document.getElementById('custom-insights');
        if (insightsEl && !insightsEl.value.trim()) {
            insightsEl.value = [
                `【选中热点】${trend.title}`,
                trend.query ? `【搜索词】${trend.query}` : '',
                trend.snippet ? `【热点摘要】${trend.snippet}` : '',
                `【融入方式】${trend.usageSuggestion || '作为目标赛道相关背景，服务于爆款骨架和账号人设。'}`
            ].filter(Boolean).join('\n');
        }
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
            hotImpactDisplay.innerText = topic.used_trend && !topic.used_trend.includes('未使用')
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
        document.getElementById('style-empty').classList.add('hidden');
        document.getElementById('style-loading').classList.remove('hidden');
        document.getElementById('style-results').classList.add('hidden');

        try {
            if (ConfigManager.getActiveConfig().provider === 'mock') {
                if (searchMode === 'search') {
                    const name = document.getElementById('acc-search-name').value.trim() || '未命名公众号';
                    const logsBox = document.getElementById('search-logs-box');
                    logsBox.classList.remove('hidden');
                    logsBox.innerHTML = '';
                    
                    UIController.addSearchLog(`正在启动模拟微信公众号爬虫，目标账号/链接: "${name}"...`, 'info');
                    setTimeout(() => UIController.addSearchLog(`[模拟] 成功连接搜狗微信搜索服务器，开始翻页检索（第1页和第2页）...`, 'success'), 200);
                    setTimeout(() => UIController.addSearchLog(`[模拟] 发现 12 篇相关推文，开始解密文章直连并进行元数据提取...`, 'info'), 400);
                    setTimeout(() => UIController.addSearchLog(`- [清单] 《避坑！买新手机最容易交的 3 个智商税》 (发布于 2026-05-18)`, 'success'), 600);
                    setTimeout(() => UIController.addSearchLog(`- [问答] 《千元机和旗舰机差的究竟是什么？到底能不能打？》 (发布于 2026-06-01)`, 'success'), 800);
                    setTimeout(() => UIController.addSearchLog(`- [剧情] 《折叠屏真的值得买吗？用完三个月我哭了》 (发布于 2026-06-05)`, 'success'), 1000);
                    setTimeout(() => UIController.addSearchLog(`[分析] 抓取样本特征分布: 清单: 4篇, 问答: 5篇, 剧情: 3篇。总字数: 14500 字。`, 'info'), 1200);
                    setTimeout(() => {
                        UIController.addSearchLog(`[分析] 开始分析推文并进行十维度风格指纹提炼...`, 'info');
                        const type = selectedPresetAccount || 'career';
                        const presetProfile = JSON.parse(JSON.stringify(PromptLibrary.getAccountPreset(type).profile));
                        presetProfile.articles = [
                            {
                                title: "避坑！买新手机最容易交的 3 个智商税",
                                content: "买新手机不要只看参数！很多商家会隐瞒这三个致命缺点：第一，屏幕护眼频闪；第二，单通道WiFi延迟；第三，塑料中框散热差。今天我们就来拆穿这些消费陷阱，防止被忽悠...",
                                publish_time: "2026-05-18 10:24:12",
                                likes: "8.4k",
                                comments: "1.2k",
                                favorites: "3.5k",
                                format: "清单"
                            },
                            {
                                title: "千元机和旗舰机差的究竟是什么？到底能不能打？",
                                content: "小王今天问我：‘波哥，千元机和五千块的旗舰机，用起来真的有那么大差别吗？’ 答案是：平时刷网页微信可能差不太多，但在三个极端场景下，旗舰机是碾压级的。第一是高负载游戏；第二是暗光拍照；第三是振动马达和双扬声器的细节体验...",
                                publish_time: "2026-06-01 12:15:30",
                                likes: "12k",
                                comments: "3.1k",
                                favorites: "5.2k",
                                format: "问答"
                            },
                            {
                                title: "折叠屏真的值得买吗？用完三个月我哭了",
                                content: "老婆说：‘老公，我想买个折叠屏手机，拍照好看，屏幕又大。’ 我二话没说给她买了一个。结果三个月后，我们两个都坐在沙发上哭了。折叠屏的膜容易起泡，转轴有时候会有沙沙的声音，售后换一次屏幕要两千多。折叠屏的痛，只有用过的人才知道...",
                                publish_time: "2026-06-05 19:40:00",
                                likes: "15k",
                                comments: "4.8k",
                                favorites: "6.9k",
                                format: "剧情"
                            }
                        ];
                        engine.setAccountStyleProfile(presetProfile);
                        UIController.displayStyleResults();
                    }, 1400);
                } else {
                    setTimeout(() => {
                        const type = selectedPresetAccount || 'career';
                        engine.setAccountStyleProfile(PromptLibrary.getAccountPreset(type).profile);
                        UIController.displayStyleResults();
                    }, 1500);
                }
            } else {
                if (searchMode === 'manual') {
                    const niche = document.getElementById('acc-niche').value.trim();
                    const posts = document.getElementById('acc-posts').value.trim();
                    await engine.extractStyle(niche, posts);
                } else {
                    const name = document.getElementById('acc-search-name').value.trim();
                    const logsBox = document.getElementById('search-logs-box');
                    logsBox.classList.remove('hidden');
                    logsBox.innerHTML = '';
                    await engine.extractStyleFromSearch(name);
                }
                UIController.displayStyleResults();
            }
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
            targetNicheDisplay.innerText = profile.positioning || profile.account_positioning || '-';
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
        if (options.autoAdvance !== false) {
            UIController.goToStep(2);
        }
    },

    toggleViralMode: (mode) => {
        viralMode = mode;
        const btnManual = document.getElementById('tab-viral-manual');
        const btnTrending = document.getElementById('tab-viral-trending');
        const fieldsManual = document.getElementById('fields-viral-manual');
        const fieldsTrending = document.getElementById('fields-viral-trending');

        if (mode === 'manual') {
            btnManual.classList.add('active');
            btnTrending.classList.remove('active');
            fieldsManual.classList.remove('hidden');
            fieldsTrending.classList.add('hidden');
        } else {
            btnManual.classList.remove('active');
            btnTrending.classList.add('active');
            fieldsManual.classList.add('hidden');
            fieldsTrending.classList.remove('hidden');
            
            // Reload topics to ensure they align with the latest extracted profile
            UIController.loadRecommendedTopics();
        }
    },

    loadRecommendedTopics: async () => {
        const container = document.getElementById('viral-hot-topics-container');
        if (!container) return;

        const profile = engine.accountStyleProfile;
        if (!profile) {
            container.innerHTML = `
                <div class="empty-state-mini">
                    <p>请先在第一步中提取风格指纹以获得推荐</p>
                </div>`;
            return;
        }

        container.innerHTML = '<div class="loading-state-mini" style="grid-column:1/-1;text-align:center;padding:20px;font-size:12px;color:var(--color-text-muted);"><div class="spinner" style="width:20px;height:20px;margin:0 auto 10px auto;"></div>正在生成账号关联的热点话题...</div>';

        try {
            let topics = [];
            if (ConfigManager.getActiveConfig().provider === 'mock') {
                // Get from PromptLibrary based on niche
                const niche = document.getElementById('acc-niche').value || profile.positioning || profile.account_positioning || '';
                topics = PromptLibrary.getMockRecommendedTopics(niche);
            } else {
                topics = await engine.getHotTopicsForAccount();
            }

            container.innerHTML = '';
            topics.forEach((t, i) => {
                const chip = document.createElement('div');
                chip.className = 'topic-chip';
                chip.innerHTML = `<span>🔥</span> <span class="topic-text">${UIController.escapeHtml(t)}</span>`;
                chip.onclick = () => UIController.selectTrendingTopic(t, chip);
                container.appendChild(chip);
            });
        } catch (e) {
            container.innerHTML = `
                <div class="empty-state-mini" style="color:var(--color-danger)">
                    <p>加载推荐话题失败: ${e.message}</p>
                </div>`;
        }
    },

    selectTrendingTopic: async (topic, chipEl) => {
        document.querySelectorAll('.trending-topics-grid .topic-chip').forEach(c => c.classList.remove('selected'));
        if (chipEl) chipEl.classList.add('selected');

        await UIController.fetchAndShowTopicDetail(topic);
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

    fetchAndShowTopicDetail: async (topic) => {
        const detailBox = document.getElementById('searched-topic-detail');
        detailBox.classList.remove('hidden');
        
        document.getElementById('detail-topic-title').innerText = topic;
        document.getElementById('detail-topic-overview').innerText = '正在联网搜索并分析话题...';
        document.getElementById('detail-topic-sample').innerText = '正在生成典型爆款样本...';
        const newsBox = document.getElementById('detail-topic-news-results');
        const impactBox = document.getElementById('detail-topic-impact');
        if (newsBox) newsBox.innerText = '正在读取实时搜索结果...';
        if (impactBox) impactBox.innerText = '正在判断热点在后续生成中的作用...';
        
        try {
            const details = await engine.searchTopicContent(topic);
            
            currentSearchedTopicDetail = details;
            
            document.getElementById('detail-topic-overview').innerText = details.overview || '';
            document.getElementById('detail-topic-sample').innerText = details.sampleContent || '';
            if (impactBox) impactBox.innerText = details.hotImpact || '该热点将作为话题背景和开头钩子使用。';
            if (newsBox) {
                const results = details.webResults || [];
                if (!results.length) {
                    newsBox.innerHTML = '<div class="empty-state-mini"><p>没有拿到实时搜索结果。</p></div>';
                } else {
                    newsBox.innerHTML = results.map((item, i) => `
                        <a class="topic-news-item" href="${UIController.escapeHtml(item.url || '#')}" target="_blank" rel="noopener noreferrer">
                            <strong>${i + 1}. ${UIController.escapeHtml(item.title || '')}</strong>
                            <span>${UIController.escapeHtml(item.source || '实时搜索')} ${item.publishedAt ? `｜${UIController.escapeHtml(item.publishedAt)}` : ''}</span>
                        </a>
                    `).join('');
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
            alert('没有可导入的话题内容！');
            return;
        }
        
        const topicTitle = document.getElementById('detail-topic-title').innerText;
        lastUsedTopic = topicTitle;
        
        // Populate Step 2 manual fields
        document.getElementById('viral-title').value = currentSearchedTopicDetail.sampleTitle || topicTitle;
        document.getElementById('viral-content').value = currentSearchedTopicDetail.sampleContent || '';
        UIController.applyTopicImpactToInsights(topicTitle, currentSearchedTopicDetail);
        
        // Switch back to manual tab to let user see it
        UIController.toggleViralMode('manual');
        
        // Trigger deconstruction
        UIController.analyzeViralSkeleton();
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
            UIController.runFinalGeneration();
        }, 300);
    },

    applyTopicImpactToInsights: (topicTitle, detail) => {
        const insightsEl = document.getElementById('custom-insights');
        const hotImpactDisplay = document.getElementById('display-hot-impact');
        if (hotImpactDisplay) {
            hotImpactDisplay.innerText = detail.hotImpact || '该热点将作为话题背景和开头钩子使用。';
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

        const title = document.getElementById('viral-title').value.trim();
        const content = document.getElementById('viral-content').value.trim();

        // Fallback to the title if lastUsedTopic is empty
        if (!lastUsedTopic) {
            lastUsedTopic = title;
        }

        try {
            if (ConfigManager.getActiveConfig().provider === 'mock') {
                setTimeout(() => {
                    const type = selectedPresetViral || 'recipe';
                    engine.setViralSkeleton(PromptLibrary.getViralPreset(type).skeleton);
                    UIController.displayViralResults();
                }, 1500);
            } else {
                await engine.decomposeViralSkeleton(title, content);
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

        // Prefill custom-topic in Step 3
        if (lastUsedTopic) {
            document.getElementById('custom-topic').value = lastUsedTopic;
            const displayEl = document.getElementById('display-custom-topic');
            if (displayEl) displayEl.innerText = lastUsedTopic;
        }

        UIController.syncStep3Summary();
        if (options.autoAdvance !== false) {
            UIController.goToStep(3);
        }
        if (options.autoGenerate !== false) {
            // Auto-run first generation to show a draft immediately
            setTimeout(() => {
                UIController.runFinalGeneration();
            }, 300);
        }
    },

    runFinalGeneration: async () => {
        if (!engine.accountStyleProfile) { alert('请先在第一步完成提取！'); UIController.switchStep(1); return; }
        if (viralMode === 'manual' && !engine.viralSkeleton) { alert('请先在第二步完成提取！'); UIController.switchStep(2); return; }
        const topic = document.getElementById('custom-topic').value.trim();
        if (!topic) { alert('请在第二步中指定话题或爆款！'); UIController.switchStep(2); return; }
        if (!UIController.checkApiKeyConfig()) return;

        // Reveal generation workspace
        const workspace = document.getElementById('generation-workspace');
        if (workspace) workspace.classList.remove('hidden');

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
                const insights = document.getElementById('custom-insights') ? document.getElementById('custom-insights').value.trim() : '';
                
                // Stage 1: Generate initial draft
                const draft = await engine.generateInitialDraft(topic, document.getElementById('override-tone').value, insights);
                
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

                document.querySelectorAll('#critique-list li').forEach(li => li.classList.add('fixed'));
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
                const refinedDraft = await engine.refineDraft(currentDraft, prompt, topic);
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

        if (profile.alreadySavedOnServer) {
            if (!isAuto) {
                alert(`分析报告已保存到项目 style_extraction 目录下：\n${profile.filename}.json`);
            }
            UIController.renderSavedProfilesList();
            return;
        }

        const dateStr = new Date().toISOString().split('T')[0];
        let accountName = '';
        let platformName = '';

        if (searchMode === 'search') {
            accountName = document.getElementById('acc-search-name').value.trim();
            const platformVal = document.getElementById('acc-platform').value;
            if (platformVal === 'wechat') platformName = '微信公众号';
            else if (platformVal === 'xiaohongshu') platformName = '小红书';
            else if (platformVal === 'zhihu') platformName = '知乎';
            else platformName = platformVal;
        } else {
            accountName = document.getElementById('acc-niche').value.trim() || profile.positioning || profile.account_positioning || '未命名';
            platformName = '手动导入';
        }

        const name = `${accountName}-${platformName}-${dateStr}`;

        const profileObj = {
            id: profile.id || 'profile-' + Date.now(),
            name: name,
            niche: document.getElementById('acc-niche').value.trim() || profile.positioning || profile.account_positioning || '',
            posts: document.getElementById('acc-posts').value.trim(),
            searchName: document.getElementById('acc-search-name').value.trim(),
            articles: profile.articles || [],
            profile: profile
        };

        try {
            const saved = await ProfileManager.saveProfile(profileObj);
            profile.id = saved.id;
            profile.filename = saved.filename;
            profile.alreadySavedOnServer = true;
            
            if (!isAuto) {
                alert(`分析报告已保存到项目 style_extraction 目录下：\n${saved.filename}.json`);
            }
            UIController.renderSavedProfilesList();
        } catch (e) {
            console.error('Failed to save profile:', e);
            if (!isAuto) alert(`保存失败: ${e.message}`);
        }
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
                UIController.toggleInputMode('manual');
            } else if (profileObj.searchName) {
                document.getElementById('acc-search-name').value = profileObj.searchName;
                document.getElementById('acc-platform').value = 'wechat';
                UIController.toggleInputMode('search');
            }

            // Tag already saved status to prevent auto-save loop
            profileObj.profile.alreadySavedOnServer = true;
            profileObj.profile.id = profileObj.id;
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
