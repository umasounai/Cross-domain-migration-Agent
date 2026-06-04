const DEFAULT_CONFIGS = [
    {
        id: 'mock-config',
        name: '本地模拟器 (无需Key)',
        provider: 'mock',
        apiKey: '',
        baseUrl: '',
        modelName: 'Local-Simulation-Model'
    },
    {
        id: 'default-gemini',
        name: 'Google Gemini 默认',
        provider: 'gemini',
        apiKey: '',
        baseUrl: '',
        modelName: 'gemini-2.5-flash'
    },
    {
        id: 'default-openai',
        name: 'OpenAI ChatGPT 默认',
        provider: 'openai',
        apiKey: '',
        baseUrl: '',
        modelName: 'gpt-4o-mini'
    }
];

// Private internal state
let _savedConfigs = [];
let _activeConfigId = 'mock-config';

/**
 * ConfigManager
 * 职责范围: 负责从 localStorage 读取、保存和删除 API 配置。维护当前的活跃配置。
 * 明确不做什么: 不涉及任何与 DOM 相关的操作，不处理 API 的实际调用。
 */
export const ConfigManager = {
    loadConfigs: () => {
        const savedList = localStorage.getItem('xtrans_api_configs_list');
        const savedActiveId = localStorage.getItem('xtrans_active_config_id');

        if (savedList) {
            try {
                _savedConfigs = JSON.parse(savedList);
            } catch (e) {
                console.error('Error parsing configs list', e);
                _savedConfigs = [...DEFAULT_CONFIGS];
            }
        } else {
            _savedConfigs = [...DEFAULT_CONFIGS];
            localStorage.setItem('xtrans_api_configs_list', JSON.stringify(_savedConfigs));
        }

        if (savedActiveId && _savedConfigs.some(c => c.id === savedActiveId)) {
            _activeConfigId = savedActiveId;
        } else {
            _activeConfigId = 'mock-config';
            localStorage.setItem('xtrans_active_config_id', _activeConfigId);
        }
        return _savedConfigs;
    },

    getActiveConfig: () => {
        const active = _savedConfigs.find(c => c.id === _activeConfigId);
        return active || DEFAULT_CONFIGS[0];
    },

    getAllConfigs: () => [..._savedConfigs],

    setActiveConfig: (id) => {
        if (_savedConfigs.some(c => c.id === id)) {
            _activeConfigId = id;
            localStorage.setItem('xtrans_active_config_id', _activeConfigId);
        }
    },

    saveConfig: (configObj) => {
        const index = _savedConfigs.findIndex(c => c.id === configObj.id);
        if (index >= 0) {
            _savedConfigs[index] = configObj;
        } else {
            _savedConfigs.push(configObj);
        }
        _activeConfigId = configObj.id;
        localStorage.setItem('xtrans_api_configs_list', JSON.stringify(_savedConfigs));
        localStorage.setItem('xtrans_active_config_id', _activeConfigId);
    },

    deleteConfig: (id) => {
        if (!id || id === 'mock-config') return false; // Cannot delete mock
        _savedConfigs = _savedConfigs.filter(c => c.id !== id);
        localStorage.setItem('xtrans_api_configs_list', JSON.stringify(_savedConfigs));

        if (_activeConfigId === id) {
            _activeConfigId = 'mock-config';
            localStorage.setItem('xtrans_active_config_id', _activeConfigId);
        }
        return true;
    }
};
