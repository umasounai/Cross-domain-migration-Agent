import { AgentClient } from '../core/AgentClient.js';

/** Saved work, version history and explicit, editable preferences. */
export class AgentPanel {
    constructor(engine) {
        this.engine = engine;
        this.editKey = null;
        this.contextEditKey = null;
        this.root = document.getElementById('agent-panel');
        this.root.querySelector('[data-action="restore"]').onclick = () => this.perform(() => this.restore());
        this.root.querySelector('[data-action="refresh"]').onclick = () => this.perform(() => this.refresh());
        this.root.querySelector('[data-action="continue"]').onclick = () => this.perform(() => this.continueTask());
        this.root.querySelector('[data-action="restart"]').onclick = () => this.perform(() => this.continueTask({ restart: true }));
        for (const action of ['retry', 'skip']) {
            this.root.querySelector(`[data-action="${action}-tool"]`).onclick = () => this.perform(() => this.continueTask({
                resolution: { callId: this.uncertainCallId, action }
            }));
        }
        this.root.querySelector('[data-action="save"]').onclick = () => this.perform(() => this.saveMemory());
        this.root.querySelector('[data-action="save-context"]').onclick = () => this.perform(() => this.saveContextMemory());
        this.root.querySelector('[data-action="accept"]').onclick = () => this.perform(async () => {
            if (!engine.agent.taskId) throw new Error('请先生成或恢复稿件');
            await AgentClient.post('accept', { taskId: engine.agent.taskId, artifactId: this.selectedArtifactId });
            this.status('已记录你接受的版本，后续相似任务可以参考。');
            await this.memories();
        });
        window.addEventListener('agent-task', () => {
            this.selectedArtifactId = null;
            this.uncertainCallId = null;
            document.getElementById('agent-recovery').classList.add('hidden');
            this.status('创作进度已保存，可继续修改或恢复。');
        });
        window.addEventListener('agent-tool-resolution', event => this.showResolution(event.detail));
        window.addEventListener('agent-account', () => { this.editKey = null; this.contextEditKey = null; this.memories().catch(() => {}); });
        window.addEventListener('agent-progress', event => {
            const item = event.detail;
            if (item.kind === 'context') this.selectedArtifactId = null;
            const list = document.getElementById('agent-events');
            const row = document.createElement('li');
            row.textContent = item.kind === 'context' ? `已选取 ${item.selectedIds.length} 条相关记忆与资料` :
                item.kind === 'tool' ? `${({ search_trends: '检索资料', retrieve_sources: '检索历史文章与参考资料', retrieve_memory: '检索记忆索引', read_memory: '读取记忆文件', fetch_post: '读取原文', read_artifact: '读取保存材料', check_constraints: '检查格式' })[item.name] || '使用工具'}：${item.status === 'error' ? '未成功，正在调整' : '已返回结果'}` :
                item.kind === 'execution_resumed' ? '已从保存的位置继续，复用已有结果' :
                item.kind === 'model_started' ? '正在处理内容，执行位置已保存' :
                item.kind === 'tool_started' ? '正在获取或检查所需资料' :
                item.kind === 'needs_tool_resolution' ? '上次工具结果未确认，等待选择重试或跳过' :
                item.kind === 'needs_human' ? '已保存进度，等待处理浏览器后继续' :
                item.kind === 'stage_failed' ? '本步未完成，已有稿件与执行位置仍保留' :
                item.kind === 'execution_completed' ? '本步骤已完成并保存' : '已完成一次内容处理';
            list.appendChild(row);
            while (list.children.length > 30) list.firstElementChild.remove();
        });
    }

    accountId() {
        const profile = this.engine.accountStyleProfile;
        const id = profile?.accountId || profile?.id;
        if (!id) throw new Error('请先提取或载入账号风格报告');
        return id;
    }

    status(text) { document.getElementById('agent-status').textContent = text; }

    showResolution(result) {
        this.uncertainCallId = result.toolCallId;
        const box = document.getElementById('agent-recovery');
        box.classList.remove('hidden');
        document.getElementById('agent-recovery-description').textContent = `${result.message} 工具：${result.toolName}；参数：${JSON.stringify(result.arguments).slice(0, 500)}`;
    }

    checkpointSummary(execution) {
        const box = document.getElementById('agent-recovery');
        box.classList.add('hidden');
        if (execution?.pendingCall?.status === 'running' && execution.pendingCall.replayPolicy !== 'safe') {
            this.showResolution({ toolCallId: execution.pendingCall.id, toolName: execution.pendingCall.name,
                arguments: execution.pendingCall.arguments, message: '上次工具执行结果未确认，继续前请选择是否重试。' });
        }
    }

    async perform(action) {
        const buttons = this.root.querySelectorAll('button');
        buttons.forEach(b => b.disabled = true);
        try { await action(); }
        catch (error) { this.status(error.message); }
        finally { buttons.forEach(b => b.disabled = false); }
    }

    async restore() {
        const snapshot = await this.engine.agent.restore(this.accountId());
        if (snapshot.draft) this.showDraft(snapshot.draft);
        document.getElementById('custom-topic').value = snapshot.task.topic;
        this.status(snapshot.draft ? '已恢复上次稿件及修改要求，可继续微调。' : '任务已恢复，尚无完成的稿件。');
        await this.refresh();
    }

    showDraft(text) {
        window.polishedPost = text;
        document.getElementById('final-post-box').textContent = text;
        document.getElementById('generation-workspace').classList.remove('hidden');
        document.getElementById('btn-copy-final').disabled = false;
    }

    async refresh() {
        await this.memories();
        const list = document.getElementById('agent-versions');
        list.replaceChildren();
        if (!this.engine.agent.taskId) return;
        const snapshot = await AgentClient.post('tasks/get', { taskId: this.engine.agent.taskId });
        this.checkpointSummary(snapshot.execution);
        for (const [index, version] of snapshot.task.versions.entries()) {
            const button = document.createElement('button');
            button.className = 'btn btn-secondary';
            button.textContent = `版本 ${index+1} · ${({ draft: '初稿', polish: '润色', refine: '微调', user_edit: '手动修改' })[version.stage] || version.stage}`;
            button.onclick = () => this.perform(async () => {
                const selected = await AgentClient.post('tasks/get', { taskId: snapshot.task.id, artifactId: version.id });
                this.showDraft(selected.draft);
                this.selectedArtifactId = version.id;
                this.status('已载入该版本；下一次微调将以它为基础，原有版本仍保留。');
            });
            list.appendChild(button);
        }
    }

    async continueTask(options = {}) {
        if (!this.engine.agent.taskId) await this.restore();
        const snapshot = await AgentClient.post('tasks/get', { taskId: this.engine.agent.taskId });
        const stage = snapshot.task.pendingStage;
        if (!stage) throw new Error('当前没有未完成的步骤，可以直接微调稿件。');
        const extra = { resume: true, executionId: snapshot.execution?.id, ...options,
            ...(stage === 'refine' ? { instruction: snapshot.task.constraints.at(-1)?.instruction } : {}) };
        let result = await this.engine.agent.stage(stage, extra);
        if (stage === 'draft') await this.engine.agent.stage('critique');
        if (stage === 'draft' || stage === 'critique') result = await this.engine.agent.stage('polish');
        if (result.text) this.showDraft(result.text);
        this.status('已继续并完成当前创作步骤。');
        await this.refresh();
    }

    async memories() {
        const list = document.getElementById('agent-memories');
        list.replaceChildren();
        const accountId = this.accountId();
        const [result, project, context] = await Promise.all([
            AgentClient.post('memory', { accountId, scope: 'external' }),
            AgentClient.post('memory', { scope: 'project' }),
            this.engine.agent.taskId ? AgentClient.post('memory', { accountId, scope: 'context', taskId: this.engine.agent.taskId }) : Promise.resolve(null)
        ]);
        if (this.accountId() !== accountId) return;
        document.getElementById('agent-project-memory').textContent = project.content;
        document.getElementById('agent-project-memory-source').textContent = `${project.source} · 只读预览，修改后对新步骤生效；继续已有检查点沿用原快照。`;
        this.renderContextMemory(context, accountId);
        if (!result.items.length) { list.textContent = '尚未保存长期偏好。'; return; }
        for (const item of result.items) {
            const row = document.createElement('div'); row.className = 'agent-memory-row';
            const text = document.createElement('span');
            const body = document.createElement('span');
            body.textContent = item.kind === 'episode' ? '已接受的历史创作案例' : item.text;
            const pointer = document.createElement('small');
            pointer.className = 'agent-memory-pointer'; pointer.textContent = `文件指针：${item.pointer}`;
            text.append(body, pointer); row.appendChild(text);
            if (item.kind === 'preference') {
                const edit = document.createElement('button'); edit.className = 'btn btn-secondary'; edit.textContent = '编辑';
                edit.onclick = () => { this.editKey = item.key; document.getElementById('agent-memory-input').value = item.text; this.status('修改后保存将替换这条偏好。'); }; row.appendChild(edit);
            }
            const remove = document.createElement('button'); remove.className = 'btn btn-secondary'; remove.textContent = '停用';
            remove.onclick = () => this.perform(async () => {
                await AgentClient.post('memory', { action: 'archive', accountId, memoryId: item.id }); await this.memories();
            });
            row.appendChild(remove); list.appendChild(row);
        }
    }

    renderContextMemory(context, accountId) {
        const list = document.getElementById('agent-context-memories');
        list.replaceChildren();
        if (!context) { list.textContent = '生成或恢复任务后可保存任务笔记。'; return; }
        for (const requirement of context.activeInstructions) {
            const item = document.createElement('p'); item.textContent = `修改要求：${requirement.instruction}`; list.appendChild(item);
        }
        for (const note of context.notes) {
            const row = document.createElement('div'); row.className = 'agent-memory-row';
            const text = document.createElement('span'); text.textContent = note.text; row.appendChild(text);
            const edit = document.createElement('button'); edit.className = 'btn btn-secondary'; edit.textContent = '编辑';
            edit.onclick = () => { this.contextEditKey = note.key; document.getElementById('agent-context-memory-input').value = note.text; }; row.appendChild(edit);
            const remove = document.createElement('button'); remove.className = 'btn btn-secondary'; remove.textContent = '移除';
            remove.onclick = () => this.perform(async () => {
                await AgentClient.post('memory', { scope: 'context', action: 'archive', accountId, taskId: context.taskId, key: note.key });
                await this.memories();
            }); row.appendChild(remove); list.appendChild(row);
        }
        if (!context.notes.length && !context.activeInstructions.length) list.textContent = '当前没有任务笔记或修改要求。';
    }

    async saveContextMemory() {
        if (!this.engine.agent.taskId) throw new Error('请先生成或恢复任务');
        const input = document.getElementById('agent-context-memory-input');
        if (!input.value.trim()) throw new Error('请输入本任务需要记住的信息');
        await AgentClient.post('memory', { scope: 'context', action: 'save', accountId: this.accountId(), taskId: this.engine.agent.taskId,
            text: input.value.trim(), key: this.contextEditKey });
        input.value = ''; this.contextEditKey = null;
        await this.memories(); this.status('已保存任务笔记，对下一新步骤生效；继续已有检查点仍使用原上下文。');
    }

    async saveMemory() {
        const input = document.getElementById('agent-memory-input');
        if (!input.value.trim()) throw new Error('请输入希望长期记住的写作偏好');
        await AgentClient.post('memory', { action: 'save', accountId: this.accountId(), text: input.value.trim(), key: this.editKey });
        input.value = ''; this.editKey = null;
        await this.memories(); this.status('长期偏好已保存，下次创作会按相关性读取。');
    }
}
