import { ConfigManager } from './ConfigManager.js';

/** HTTP transport for persisted agent tasks. Credentials only accompany requests. */
export class AgentClient {
    constructor() { this.taskId = null; this.accountId = null; }

    static async post(path, data = {}) {
        const response = await fetch(`/api/agent/${path}`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.message || `请求失败 (${response.status})`);
        return result;
    }

    static async poll(jobId, taskId = null) {
        let cursor = 0;
        for (;;) {
            const job = await AgentClient.post('jobs/get', { jobId });
            if (taskId) {
                const snapshot = await AgentClient.post('tasks/get', { taskId, after: cursor });
                for (const event of snapshot.events) {
                    cursor = event.seq;
                    window.dispatchEvent(new CustomEvent('agent-progress', { detail: event }));
                }
            }
            if (job.status === 'completed') return job.result;
            if (['failed', 'interrupted'].includes(job.status)) {
                const error = new Error(job.error || '操作已中断，可从检查点继续');
                error.terminal = true;
                throw error;
            }
            await new Promise(resolve => setTimeout(resolve, 1000));
        }
    }

    static async run(kind, payload) {
        if (kind === 'stage' && !payload.requestId) payload = { ...payload, requestId: crypto.randomUUID() };
        const job = await AgentClient.post('jobs/start', { kind, payload: { ...payload, config: ConfigManager.getActiveConfig() } });
        if (payload.taskId) localStorage.setItem(`xtrans_job_${payload.taskId}`, job.id);
        try {
            const result = await AgentClient.poll(job.id, payload.taskId);
            if (payload.taskId) localStorage.removeItem(`xtrans_job_${payload.taskId}`);
            return result;
        } catch (error) {
            if (error.terminal && payload.taskId) localStorage.removeItem(`xtrans_job_${payload.taskId}`);
            throw error;
        }
    }

    async start(profile, skeleton, topic, tone, insights) {
        const task = await AgentClient.post('tasks/create', { profile, skeleton, topic, tone, insights, accountId: profile.accountId || profile.id });
        this.taskId = task.id;
        this.accountId = task.accountId;
        profile.accountId = task.accountId;
        localStorage.setItem(`xtrans_task_${task.accountId}`, task.id);
        window.dispatchEvent(new CustomEvent('agent-task', { detail: task }));
        return task;
    }

    async stage(stage, extra = {}) {
        if (!this.taskId) throw new Error('请先生成文章，或恢复已保存的任务');
        const result = await AgentClient.run('stage', { taskId: this.taskId, stage, ...extra });
        if (result.status === 'needs_tool_resolution') {
            window.dispatchEvent(new CustomEvent('agent-tool-resolution', { detail: result }));
            throw new Error(result.message);
        }
        if (result.status === 'needs_human') throw new Error(`${result.message}，然后点击“继续当前步骤”。`);
        return result;
    }

    async restore(accountId, taskId = null) {
        taskId ||= localStorage.getItem(`xtrans_task_${accountId}`);
        if (!taskId) {
            const tasks = await AgentClient.post('tasks/list', { accountId });
            taskId = tasks.items[0]?.id;
        }
        if (!taskId) throw new Error('当前账号没有可恢复的任务');
        let snapshot = await AgentClient.post('tasks/get', { taskId });
        if (snapshot.task.accountId !== accountId) throw new Error('任务不属于当前账号');
        this.taskId = taskId;
        this.accountId = accountId;
        const pending = localStorage.getItem(`xtrans_job_${taskId}`);
        if (pending) {
            try { await AgentClient.poll(pending, taskId); }
            catch (error) { /* A failed stage still has recoverable earlier versions. */ }
            finally { localStorage.removeItem(`xtrans_job_${taskId}`); }
            snapshot = await AgentClient.post('tasks/get', { taskId });
        }
        window.dispatchEvent(new CustomEvent('agent-task', { detail: snapshot.task }));
        return snapshot;
    }
}
