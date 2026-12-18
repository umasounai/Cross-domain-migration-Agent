/**
 * ProfileManager
 * 职责范围: 负责从 local server (或本地 localStorage 降级) 读取、保存和删除分析好的账号风格指纹报告。
 * 明确不做什么: 不涉及任何 DOM 操作，不处理 API 调用。
 */
export const ProfileManager = {
    getAllProfiles: async () => {
        try {
            const res = await fetch('/api/list-profiles');
            if (res.ok) {
                const list = await res.json();
                return list.sort((a, b) => b.updatedAt - a.updatedAt);
            }
        } catch (e) {
            console.warn('API list-profiles failed, falling back to localStorage', e);
        }

        // Fallback to localStorage
        const savedList = localStorage.getItem('xtrans_saved_profiles_list');
        if (savedList) {
            try {
                const list = JSON.parse(savedList);
                return list.sort((a, b) => b.updatedAt - a.updatedAt);
            } catch (e) {
                console.error('Error parsing localStorage profiles', e);
                return [];
            }
        }
        return [];
    },

    getProfileById: async (id) => {
        const list = await ProfileManager.getAllProfiles();
        return list.find(p => p.id === id) || null;
    },

    saveProfile: async (profileObj) => {
        const now = Date.now();
        let targetId = profileObj.id;
        if (!targetId) {
            targetId = 'profile-' + now;
        }

        const newProfile = {
            id: targetId,
            accountId: profileObj.accountId || profileObj.profile?.accountId || targetId,
            name: profileObj.name || '未命名报告',
            niche: profileObj.niche || '',
            posts: profileObj.posts || '',
            searchName: profileObj.searchName || '',
            platform: profileObj.platform || '',
            articles: profileObj.articles || [],
            profile: profileObj.profile || null,
            updatedAt: now
        };

        // Save to Server
        let savedOnServer = false;
        try {
            const res = await fetch('/api/save-profile', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(newProfile)
            });
            if (res.ok) {
                const result = await res.json();
                newProfile.filename = result.filename;
                savedOnServer = !!result.filename;
            } else {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.message || `保存接口返回 ${res.status}`);
            }
        } catch (e) {
            console.warn('API save-profile failed, falling back to localStorage', e);
        }
        newProfile.savedOnServer = savedOnServer;

        // Keep localStorage synchronized as fallback robust cache
        let list = [];
        const savedList = localStorage.getItem('xtrans_saved_profiles_list');
        if (savedList) {
            try {
                list = JSON.parse(savedList);
            } catch (e) {}
        }
        const index = list.findIndex(p => p.id === targetId);
        if (index >= 0) {
            list[index] = newProfile;
        } else {
            list.push(newProfile);
        }
        localStorage.setItem('xtrans_saved_profiles_list', JSON.stringify(list));

        return newProfile;
    },

    deleteProfile: async (id) => {
        if (!id) return false;
        
        const profileObj = await ProfileManager.getProfileById(id);
        if (profileObj && profileObj.filename) {
            try {
                await fetch('/api/delete-profile', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ filename: profileObj.filename })
                });
            } catch (e) {
                console.warn('API delete-profile failed', e);
            }
        }

        // Delete from localStorage fallback cache
        let list = [];
        const savedList = localStorage.getItem('xtrans_saved_profiles_list');
        if (savedList) {
            try {
                list = JSON.parse(savedList);
            } catch (e) {}
        }
        const originalLength = list.length;
        list = list.filter(p => p.id !== id);
        if (list.length < originalLength) {
            localStorage.setItem('xtrans_saved_profiles_list', JSON.stringify(list));
            return true;
        }
        return true;
    }
};
