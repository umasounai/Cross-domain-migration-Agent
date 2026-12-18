import { ConfigManager } from '../core/ConfigManager.js';
import { AgentClient } from '../core/AgentClient.js';
import { renderMessageContent } from './MessageRenderer.js';

const $ = selector => document.querySelector(selector);
const el = (tag, className = '', text = '') => {
    const node = document.createElement(tag);
    node.className = className;
    node.textContent = text;
    return node;
};
const button = (text, action, className = '') => {
    const node = el('button', className, text);
    node.type = 'button';
    node.addEventListener('click', () => Promise.resolve().then(action).catch(notice));
    return node;
};
const notice = error => { $('#notice').textContent = error?.message || String(error || ''); };
const jobError = job => {
    if (/对话回复需要 kind=|反思或复核结果格式无效/.test(job?.error || '')) return '模型回复格式异常，本轮进度已保存。可继续重试或重新执行当前步骤。';
    if (/模型接口返回 HTTP 429/.test(job?.error || '')) return '模型服务暂时限流（HTTP 429），本轮进度已保存，请稍后继续。';
    return job?.error;
};
async function api(path, data = {}) {
    const response = await fetch(`/api/workspace/${path}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.message || '请求未完成');
    return result;
}
const stageLabels = { respond: '组织回复', research: '检索证据', critique: '检查稿件', polish: '修改稿件', verify: '复核修改' };
const graphLabels = { supervisor: '识别任务', research: '检索证据', structure: '解构参考', external_structure: '解构参考',
    persona: '检索账号记忆', context_builder: '汇总创作材料', outline: '规划大纲', writer: '组织回复',
    research_answer: '检索并回答', evaluator: '评审稿件', reflect: '确定修改重点', revision: '定向修改', verify: '复核修改' };
const toolLabels = { analyze_account_style: '分析账号风格', decompose_reference: '解构参考内容', list_account_posts: '查找账号帖子', fetch_post: '读取参考原文', search_trends: '检索话题资料', retrieve_sources: '检索历史文章与参考资料', retrieve_memory: '检索记忆索引', read_memory: '读取记忆正文', read_artifact: '读取保存的材料', check_constraints: '检查明确约束' };
const statusLabels = { resolved: '已解决', open: '仍需修改', unverified: '待确认' };
const verdictLabels = { passed: '本轮检查通过', needs_revision: '仍有待修改项', needs_review: '有待确认项', suggestions: '有表达建议' };
const state = { projects: [], project: null, conversation: null, snapshots: new Map(), watching: new Set(), selection: 0 };

ConfigManager.loadConfigs();
function models() {
    $('#model-select').replaceChildren(...ConfigManager.getAllConfigs().map(c => {
        const option = el('option', '', c.name || c.modelName || c.provider);
        option.value = c.id;
        return option;
    }));
    $('#model-select').value = ConfigManager.getActiveConfig().id;
}
function config() {
    const active = ConfigManager.getActiveConfig();
    if (!active.apiKey?.trim()) {
        openSettings();
        throw new Error('请先在模型设置中保存 API Key。');
    }
    return active;
}
async function bootstrap() {
    closeProjectMenu();
    state.projects = (await api('bootstrap')).projects;
    renderSidebar();
}
function closeProjectMenu() {
    const menu = $('#project-action-menu');
    if (!menu) return;
    const trigger = document.querySelector('.project-more[aria-expanded="true"]');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    menu.hidden = true;
    menu.replaceChildren();
}
function openProjectMenu(project, trigger) {
    const menu = $('#project-action-menu');
    const wasOpen = !menu.hidden && menu.dataset.projectId === project.id;
    closeProjectMenu();
    if (wasOpen) return;
    menu.dataset.projectId = project.id;
    const action = (label, handler, className = '') => {
        const item = button(label, () => { closeProjectMenu(); return handler(); }, className);
        item.setAttribute('role', 'menuitem');
        return item;
    };
    menu.append(
        action('重命名', () => openRenameProject(project)),
        action(project.pinned ? '取消置顶' : '置顶', () => toggleProjectPin(project)),
        action('删除项目', () => openDeleteProject(project), 'danger-action')
    );
    menu.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
    const rect = trigger.getBoundingClientRect();
    menu.style.left = `${Math.max(10, Math.min(rect.right - menu.offsetWidth, innerWidth - menu.offsetWidth - 10))}px`;
    const below = rect.bottom + 6;
    menu.style.top = `${below + menu.offsetHeight < innerHeight - 10 ? below : Math.max(10, rect.top - menu.offsetHeight - 6)}px`;
    menu.querySelector('[role=menuitem]')?.focus();
}
function renderSidebar() {
    const nav = $('#project-list');
    nav.replaceChildren();
    if (!state.projects.length) nav.append(el('p', 'muted', '从一个账号开始，建立你的创作空间。'));
    for (const project of state.projects) {
        const item = el('div', 'project-item');
        const selected = project.id === state.project?.id;
        const row = el('div', `project-row${selected ? ' active' : ''}`);
        const head = button('', () => selectProject(project.id), `project-heading${selected ? ' active' : ''}`);
        head.dataset.projectId = project.id;
        head.append(el('span', 'project-icon', '▱'), el('span', 'project-name', project.name));
        if (project.pinned) head.append(el('span', 'project-pin', '📌'));
        if (project.status !== 'ready') head.append(el('span', 'project-state', project.status === 'analyzing' ? '分析中' : '待继续'));
        const more = button('···', () => openProjectMenu(project, more), 'project-more');
        more.setAttribute('aria-label', `${project.name}的更多操作`);
        more.setAttribute('aria-haspopup', 'menu');
        more.setAttribute('aria-expanded', 'false');
        row.append(head, more);
        item.append(row);
        if (selected) {
            const chats = el('div', 'conversation-list');
            for (const conversation of project.conversations || []) {
                const chat = button(conversation.title, () => selectConversation(conversation.id), `conversation-item${conversation.id === state.conversation?.id ? ' active' : ''}`);
                chat.dataset.conversationId = conversation.id;
                chats.append(chat);
            }
            if (project.status === 'ready') chats.append(button('＋ 新对话', () => createConversation(project.id), 'new-chat'));
            item.append(chats);
        }
        nav.append(item);
    }
}
function openRenameProject(project) {
    const dialog = $('#rename-project-dialog');
    dialog.dataset.projectId = project.id;
    dialog.querySelector('[name=name]').value = project.name;
    dialog.querySelector('.form-error').textContent = '';
    dialog.showModal();
    dialog.querySelector('[name=name]').focus();
    dialog.querySelector('[name=name]').select();
}
async function toggleProjectPin(project) {
    const result = await api('project/pin', { projectId: project.id, pinned: !project.pinned });
    if (state.project?.id === project.id) state.project = result.project;
    await bootstrap();
}
function openDeleteProject(project) {
    const dialog = $('#delete-project-dialog');
    dialog.dataset.projectId = project.id;
    $('#delete-project-description').textContent = `确定删除「${project.name}」吗？此操作无法撤销。`;
    dialog.querySelector('.form-error').textContent = '';
    dialog.showModal();
}
function rememberSelection() {
    localStorage.setItem('xtrans_chat_selection', JSON.stringify({ projectId: state.project?.id, conversationId: state.conversation?.id }));
    if (state.project && state.conversation) localStorage.setItem(`xtrans_chat_project_${state.project.id}`, state.conversation.id);
}
async function selectProject(id, preferredConversation = null) {
    const generation = ++state.selection;
    const result = await api('project/get', { projectId: id });
    if (generation !== state.selection) return;
    state.project = result.project;
    document.body.classList.remove('sidebar-open');
    state.conversation = null;
    const item = state.projects.find(p => p.id === id);
    if (item) Object.assign(item, { ...result.project, conversations: result.conversations });
    $('#project-title').textContent = result.project.name;
    $('#profile-button').disabled = result.project.status !== 'ready';
    $('#memory-button').disabled = result.project.status !== 'ready';
    if (result.project.status === 'ready' && result.conversations.length) {
        const preferred = preferredConversation || localStorage.getItem(`xtrans_chat_project_${id}`);
        const target = result.conversations.find(c => c.id === preferred) || result.conversations[0];
        await selectConversation(target.id);
    } else {
        renderSidebar(); renderWelcome(); updateComposer(); rememberSelection();
    }
    if (result.project.jobId && result.project.status !== 'ready') watchJob(result.project.jobId, 'project', id);
}
async function createConversation(projectId) {
    const conversation = await api('conversation/create', { projectId });
    await bootstrap();
    await selectConversation(conversation.id);
    $('#message-input').focus();
}
async function selectConversation(id) {
    const generation = ++state.selection;
    const snapshot = await api('conversation/get', { conversationId: id });
    if (generation !== state.selection) return;
    state.snapshots.set(id, snapshot);
    state.conversation = snapshot.conversation;
    $('#conversation-title').textContent = snapshot.conversation.title;
    document.body.classList.remove('sidebar-open');
    notice(''); renderSidebar(); renderMessages(snapshot); updateComposer(); rememberSelection();
    if (snapshot.job && ['queued', 'running'].includes(snapshot.job.status)) watchJob(snapshot.job.id, 'conversation', id);
}
function renderWelcome() {
    $('#messages').replaceChildren();
    $('#recovery').replaceChildren();
    const welcome = el('div', 'welcome');
    welcome.append(el('div', 'welcome-icon', '✳'), el('span', 'eyebrow', 'YOUR VOICE, WITH MORE POSSIBILITY'));
    const project = state.project;
    if (project && project.status !== 'ready') {
        welcome.append(el('h1', '', project.status === 'analyzing' ? '正在认识这个账号…' : '继续完成账号分析'), el('p', '', project.error || '读取真实样本、分析表达风格，建立专属账号画像。'));
        const actions = el('div', 'suggestions');
        actions.append(button('继续账号分析', () => resumeProject(), 'suggestion'), button('补充真实代表帖子', () => supplementProject(), 'suggestion'));
        welcome.append(actions);
    } else {
        welcome.append(el('h1', '', project ? `今天，为「${project.name}」写点什么？` : '让内容，更像你。'), el('p', '', project ? '聊选题、拆解参考，或直接开始写作。需要的工具会在对话中按需调用。' : '为每个账号建立独立项目，让画像、偏好和创作积累都有归属。'));
        const suggestions = el('div', 'suggestions');
        for (const [title, sub, prompt] of [
            ['从一个想法开始', '把零散灵感写成适合账号的内容', '我想写一篇新内容，请先帮我梳理选题。'],
            ['拆解一篇参考', '提炼结构，找到可迁移的表达', '我想拆解一篇参考内容，接下来发给你。'],
            ['查找近期选题', '按账号定位搜索近期案例', '结合我的账号画像，搜索近期案例并推荐几个适合写的选题，附上来源链接。'],
            ['打磨现有稿件', '保留你的声音，让表达更清晰', '我想修改一篇稿件，接下来发给你。']
        ]) {
            const card = button(title, async () => {
                if (!state.project) { $('#project-dialog').showModal(); return; }
                if (!state.conversation) await createConversation(project.id);
                $('#message-input').value = prompt; $('#message-input').focus();
            }, 'suggestion');
            card.append(el('small', '', sub)); suggestions.append(card);
        }
        welcome.append(suggestions);
        welcome.append(el('div', 'welcome-tags', '◌ 账号画像　　◌ 分层记忆　　◌ 按需工具'));
        if (project && !state.conversation) welcome.append(button('＋ 开始新对话', () => createConversation(project.id), 'primary'));
    }
    $('#messages').append(welcome);
    $('#conversation-title').textContent = project?.status === 'ready' ? '新对话' : '账号创作空间';
}
function updateComposer() {
    const snapshot = state.snapshots.get(state.conversation?.id);
    const pending = snapshot?.task.chatTurn && snapshot.task.chatTurn.phase !== 'done';
    const disabled = !state.conversation || state.project?.status !== 'ready' || pending;
    $('#message-input').disabled = Boolean(disabled);
    $('#send-button').disabled = Boolean(disabled);
    $('#message-input').placeholder = pending ? '正在处理本轮对话…' : state.conversation ? '发送消息，或粘贴想要参考、修改的内容…' : '选择账号项目，开始对话…';
}
function eventsFor(snapshot, turnId) {
    const start = snapshot.messages.find(m => m.turnId === turnId && m.role === 'user')?.createdAt || 0;
    const later = snapshot.messages.find(m => m.role === 'user' && m.createdAt > start)?.createdAt || Infinity;
    return snapshot.events.filter(e => e.time >= start && e.time < later);
}
function executionDetails(message, snapshot, busy = false) {
    const events = eventsFor(snapshot, message.turnId);
    const details = el('details', 'execution'); details.dataset.key = message.id;
    const report = message.report;
    const processing = busy && ['queued', 'running'].includes(snapshot.job?.status);
    const progress = snapshot.execution?.retryAt ? '模型服务限流 · 等待后自动重试' : snapshot.execution?.outputRepairAttempts ? '正在整理回复 · 自动检查格式' : '正在处理 · '+(stageLabels[snapshot.execution?.stage] || '准备回复');
    const summary = el('summary', '', busy ? (processing ? progress : '本轮回复已暂停 · 可继续') : report ? `执行与复核摘要 · ${verdictLabels[report.verdict] || '已检查'}` : '执行摘要 · 已完成回复');
    details.append(summary);
    const body = el('div', 'execution-body');
    // Display only host-recorded actions. Provider reasoning and GUI reasoning
    // strings are never rendered as a transcript or exposed as thought content.
    const seen = new Set();
    const webSourceIds = new Set();
    let measuredCalls = 0;
    let totalTokens = 0;
    for (const event of events) {
        let label = '';
        let symbol = '✓';
        if (event.kind === 'execution_completed') label = (stageLabels[event.stage] || '回复')+' · 完成';
        if (event.kind === 'graph_node' && graphLabels[event.node] && event.status === 'completed') {
            label = graphLabels[event.node] + ' · ' + Math.round(event.durationMs) + ' ms';
        }
        if (event.kind === 'model' && Number.isInteger(event.tokens?.totalTokens)) {
            measuredCalls++;
            totalTokens += event.tokens.totalTokens;
        }
        if (event.kind === 'tool') {
            const statuses = { completed: '完成', failed: '未成功', error: '未成功', partial: '仅读取部分内容', skipped: '已跳过' };
            const method = event.name === 'fetch_post' && event.method?.startsWith('gui_web') ? '（GUI）' : '';
            label = (toolLabels[event.name] || '执行工具')+method+' · '+(statuses[event.status] || '已返回结果');
            if (['failed', 'error'].includes(event.status)) symbol = '!';
            else if (event.status !== 'completed') symbol = '·';
        }
        if (event.kind === 'tool_fallback') { label = '常规读取未成功 · 已切换 GUI 浏览器'; symbol = '↗'; }
        if (event.kind === 'model_rate_limited') { label = event.automatic ? '模型服务限流 · 延迟重试' : '模型服务限流 · 已保存进度'; symbol = '…'; }
        if (event.kind === 'saved_output_recovered') { label = '已复用保存的回复 · 无需重新请求模型'; symbol = '✓'; }
        if (event.kind === 'needs_human' && event.name === 'fetch_post') { label = '读取参考原文 · 等待浏览器授权、登录或验证'; symbol = '…'; }
        if (event.kind === 'tool' && event.name === 'search_trends') {
            for (const id of event.sourceIds || []) webSourceIds.add(id);
        }
        if (label && !seen.has(label)) {
            const row = el('div', `activity-row${symbol === '!' ? ' activity-error' : ''}`); row.append(el('span', '', symbol), el('span', '', label));
            if (event.message && ['failed', 'error', 'partial'].includes(event.status)) row.append(el('small', '', event.message));
            body.append(row); seen.add(label);
        }
    }
    if (measuredCalls) body.append(el('p', '', `模型报告用量：${totalTokens} tokens（${measuredCalls} 次调用）`));
    const webSources = (snapshot.task.sources || []).filter(source => webSourceIds.has(source.id));
    if (webSources.length) {
        const list = el('ul');
        for (const source of webSources) {
            let url;
            try { url = new URL(source.url); } catch { continue; }
            if (!['https:', 'http:'].includes(url.protocol)) continue;
            const link = el('a', '', source.title || url.hostname);
            link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer';
            const item = el('li');
            item.append(link, [source.source, source.publishedAt].filter(Boolean).map(value => ' · ' + value).join(''));
            list.append(item);
        }
        if (list.childElementCount) body.append(el('div', 'reflection-heading', '检索到的网页'), list);
    }
    if (busy) body.append(el('p', '', '模型和工具的执行状态会持续保存，可在中断后继续。'));
    if (report) renderReport(body, report, snapshot);
    if (!busy && !report && !seen.size) body.append(el('p', '', '直接回复本轮问题，无需进入稿件检查。'));
    details.append(body); return details;
}
function renderReport(body, report, snapshot) {
    body.append(el('div', 'reflection-heading', report.phase === 'verification' ? '发现问题 → 修改内容 → 复核结果' : '本轮稿件检查'));
    body.append(el('p', 'reflection-note', '以下为执行与复核摘要。关联依据表示可追溯；事实和表达质量的模型复核仍需判断。'));
    if (report.evaluationIncomplete) body.append(el('p', 'reflection-note', '模型评审未完成，已保留稿件和程序检查结果，等待人工复审。'));
    const versions = el('div', 'version-link');
    const versionName = id => '版本 '+(snapshot.task.versions.findIndex(v => v.id === id)+1);
    versions.append(button('查看检查稿件 · '+versionName(report.draftId), () => showArtifact(snapshot.task, report.draftId)));
    if (report.sourceDraftId) versions.append(button('查看修改前稿件 · '+versionName(report.sourceDraftId), () => showArtifact(snapshot.task, report.sourceDraftId)));
    body.append(versions);
    if (!report.issues.length) body.append(el('p', '', report.verdict === 'needs_review' ?
        '部分维度缺少足够材料，请人工复审。' : '本轮未发现需要修改的问题。'));
    const dimensionLabels = { style: '风格', structure: '结构', fact: '事实', constraint: '指令', originality: '原创性' };
    const dimensionStatuses = { passed: '通过', needs_revision: '待修改', needs_review: '待确认', suggestions: '有建议' };
    const assessed = Object.entries(report.dimensions || {}).filter(([key, status]) => dimensionLabels[key] && dimensionStatuses[status]);
    if (assessed.length) body.append(el('p', '', assessed.map(([key, status]) => dimensionLabels[key] + ' ' + dimensionStatuses[status]).join(' · ')));
    for (const issue of report.issues) {
        const card = el('div', 'issue');
        const title = el('div', 'issue-title');
        title.append(el('span', `status ${issue.status}`, statusLabels[issue.status] || '待确认'), el('span', '', '发现：'+(issue.explanation || '待确认的问题')));
        card.append(title);
        if (issue.quote) card.append(el('blockquote', '', '问题引用：'+issue.quote));
        for (const basis of issue.basis || []) {
            const line = el('small', '', `依据：${basis.label}${basis.valid ? ' · 已关联' : ' · 未关联'}`);
            if (basis.valid && basis.url) {
                try {
                    const url = new URL(basis.url);
                    if (url.protocol === 'https:') { const link = el('a', '', ' 查看来源 ↗'); link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; line.append(link); }
                } catch { /* malformed provenance remains plain text */ }
            }
            card.append(line);
            if (basis.excerpt) card.append(el('small', '', '「'+basis.excerpt+'」'));
        }
        card.append(el('p', '', '修改建议：'+issue.action));
        if (issue.verification) card.append(el('p', '', `${issue.verificationMethod === 'rule' ? '程序复核' : '模型复核'}：${issue.verification}`));
        body.append(card);
    }
    if (report.changes.length) {
        body.append(el('div', 'reflection-heading', '修改摘录'));
        for (const change of report.changes) {
            const row = el('div', 'change');
            if (change.before) row.append(el('p', 'before', '修改前：'+change.before));
            if (change.after) row.append(el('p', 'after', '修改后：'+change.after));
            body.append(row);
        }
        body.append(el('small', 'reflection-note', '显示部分差异；完整稿件版本保存在对话的材料记录中。'));
    }
}
function renderCitations(message, snapshot) {
    const sources = [...new Map((message.citations || []).map(item => [item.chunkId, item])).values()];
    if (!sources.length) return null;
    const details = el('details', 'source-citations');
    details.dataset.key = `sources-${message.id}`;
    details.append(el('summary', '', `参考来源 · ${sources.length}`));
    details.append(el('p', 'reflection-note', '以下片段与正文中的资料标记对应，可展开查看原文；来源关联不代表事实已核实。'));
    for (const source of sources) {
        const card = el('div', 'source-citation');
        card.append(el('strong', '', `${source.marker} ${source.title}`));
        card.append(el('blockquote', '', source.text));
        card.append(el('small', '', `${source.sourceType === 'account_article' ? '账号历史文章' : '参考资料'} · 原文第 ${source.start + 1}–${source.end} 字${source.complete === false ? ' · 已采集部分' : ''}`));
        if (source.url) {
            try {
                const url = new URL(source.url);
                if (['http:', 'https:'].includes(url.protocol)) {
                    const link = el('a', '', '打开来源 ↗');
                    link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; card.append(link);
                }
            } catch { /* Invalid source addresses stay non-clickable. */ }
        }
        card.append(button('查看保存的原文', () => showArtifact(snapshot.task, source.artifactId)));
        details.append(card);
    }
    return details;
}
function renderMessages(snapshot) {
    if (snapshot.conversation.id !== state.conversation?.id) return;
    const opened = new Set([...document.querySelectorAll('.execution[open], .source-citations[open]')].map(d => d.dataset.key));
    const scroll = $('#message-scroll');
    const atBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 90;
    $('#messages').replaceChildren(); $('#recovery').replaceChildren();
    if (!snapshot.messages.length) { renderWelcome(); return; }
    for (const message of snapshot.messages) {
        const row = el('article', `message ${message.role}`); row.dataset.messageId = message.id;
        if (message.role === 'assistant') {
            const label = el('div', 'assistant-label'); label.append(el('span', 'avatar', '✳'), el('span', '', 'X-TRANSFER')); row.append(label);
            row.append(executionDetails(message, snapshot));
        }
        row.append(message.role === 'assistant' ? renderMessageContent(message.content) : el('div', 'message-body', message.content));
        if (message.role === 'assistant') {
            const citations = renderCitations(message, snapshot);
            if (citations) row.append(citations);
            const actions = el('div', 'message-actions');
            actions.append(button('复制', async () => { await navigator.clipboard.writeText(message.content); notice('已复制'); }));
            if (message.kind === 'draft') actions.append(button('接受此稿', async () => {
                await AgentClient.post('accept', { taskId: snapshot.task.id, artifactId: message.artifactId }); notice('已记录接受的稿件，作为账号的写作记忆。');
            }));
            row.append(actions);
        }
        $('#messages').append(row);
    }
    const turn = snapshot.task.chatTurn;
    if (turn && turn.phase !== 'done') {
        const row = el('article', 'message assistant');
        const running = snapshot.job && ['queued', 'running'].includes(snapshot.job.status);
        const label = el('div', 'assistant-label'); label.append(el('span', running ? 'busy-dot' : 'avatar', running ? '' : '✳'), el('span', '', running ? '正在处理' : '等待继续')); row.append(label);
        row.append(executionDetails({ id: 'pending-'+turn.id, turnId: turn.id }, snapshot, true));
        if (turn.reply?.kind === 'draft' && turn.reply.text) {
            row.append(el('div', 'draft-status', running ? '稿件已生成 · 正在检查' : '稿件已保存 · 检查尚未完成'));
            row.append(renderMessageContent(turn.reply.text));
            const citations = renderCitations({ ...turn.reply, id: 'pending-'+turn.id }, snapshot);
            if (citations) row.append(citations);
            const actions = el('div', 'message-actions');
            actions.append(button('复制当前稿件', async () => { await navigator.clipboard.writeText(turn.reply.text); notice('已复制当前稿件，检查尚未完成。'); }));
            row.append(actions);
        }
        $('#messages').append(row);
        if (!running) {
            const pending = snapshot.execution?.pendingCall;
            const uncertain = pending?.status === 'running' && pending.replayPolicy === 'review';
            $('#recovery').append(el('p', '', jobError(snapshot.job) || (uncertain ? '上次工具调用结果尚未确认，请选择继续方式。' : '本轮尚未完成，可以从已保存的位置继续。')));
            if (uncertain) {
                $('#recovery').append(el('p', '', `${toolLabels[pending.name] || pending.name}：重试可能再次访问外部服务。`));
                $('#recovery').append(button('跳过未确认的工具', () => resumeTurn({ callId: pending.id, action: 'skip' })), button('重试此工具', () => resumeTurn({ callId: pending.id, action: 'retry' })));
            } else {
                if (snapshot.task.status === 'needs_human' || snapshot.execution?.hasSavedOutput || snapshot.execution?.reviewUpgradeAvailable || snapshot.execution?.phase === 'tools' || (snapshot.execution?.modelAttempts || 0) < 5) $('#recovery').append(button(snapshot.task.status === 'needs_human' ? '已处理浏览器提示，继续' : '继续本轮回复', () => resumeTurn()));
                if (snapshot.job?.status === 'failed') $('#recovery').append(button('重新执行当前步骤', () => resumeTurn(undefined, true)));
            }
        }
    }
    for (const details of document.querySelectorAll('.execution, .source-citations')) if (opened.has(details.dataset.key)) details.open = true;
    if (atBottom) scroll.scrollTop = scroll.scrollHeight;
}
async function refreshConversation(id) {
    const snapshot = await api('conversation/get', { conversationId: id });
    state.snapshots.set(id, snapshot);
    if (id === state.conversation?.id) { state.conversation = snapshot.conversation; renderMessages(snapshot); updateComposer(); }
    if (id === state.conversation?.id) $('#conversation-title').textContent = snapshot.conversation.title;
    return snapshot;
}
async function watchJob(jobId, kind, ownerId) {
    if (state.watching.has(jobId)) return;
    state.watching.add(jobId);
    try {
        for (;;) {
            const job = await AgentClient.post('jobs/get', { jobId });
            if (kind === 'conversation') await refreshConversation(ownerId);
            if (!['queued', 'running'].includes(job.status)) {
                await bootstrap();
                if (kind === 'project' && ownerId === state.project?.id) {
                    const result = await api('project/get', { projectId: ownerId });
                    state.project = result.project;
                    if (result.project.status === 'ready' && !result.conversations.length) await createConversation(ownerId);
                    else await selectProject(ownerId);
                    $('#profile-button').disabled = result.project.status !== 'ready'; $('#memory-button').disabled = result.project.status !== 'ready';
                }
                if (job.status === 'failed' || job.status === 'interrupted') {
                    // The active conversation already shows its recovery panel.
                    notice(kind === 'conversation' && ownerId === state.conversation?.id ? '' : jobError(job) || '任务中断，可以继续');
                }
                break;
            }
            await new Promise(resolve => setTimeout(resolve, 850));
        }
    } catch (error) { notice(new Error(`连接已断开，刷新后可恢复。${error.message}`)); }
    finally { state.watching.delete(jobId); }
}
async function sendTurn(payload) {
    const id = state.conversation.id;
    const result = await api('conversation/send', { conversationId: id, ...payload, config: config() });
    await refreshConversation(id); await bootstrap(); watchJob(result.job.id, 'conversation', id);
}
async function resumeTurn(resolution, restart = false) {
    const snapshot = state.snapshots.get(state.conversation.id);
    await sendTurn({ resume: true, turnId: snapshot.task.chatTurn.id, resolution, restart });
}
async function resumeProject(posts) {
    const id = state.project.id;
    const result = await api('project/resume', { projectId: id, posts, config: config() });
    notice('正在继续分析账号…'); watchJob(result.job.id, 'project', id);
}
function supplementProject() {
    $('#info-title').textContent = '补充真实代表帖子';
    const form = el('form'); const area = el('textarea'); area.rows = 9; area.required = true; area.maxLength = 40000; area.setAttribute('aria-label', '补充代表帖子');
    const submit = el('button', 'primary', '保存样本并继续分析'); submit.type = 'submit';
    form.append(area, submit); form.addEventListener('submit', async event => { event.preventDefault(); try { await resumeProject(area.value); $('#info-dialog').close(); } catch (e) { notice(e); } });
    $('#info-content').replaceChildren(form); $('#info-dialog').showModal();
}
function openSettings() {
    const configs = ConfigManager.getAllConfigs();
    $('#config-select').replaceChildren(...configs.map(c => { const o = el('option', '', c.name || c.modelName || c.provider); o.value = c.id; return o; }));
    $('#config-select').value = ConfigManager.getActiveConfig().id; fillConfig(ConfigManager.getActiveConfig());
    if (!$('#settings-dialog').open) $('#settings-dialog').showModal();
}
function fillConfig(c) {
    $('#settings-form').dataset.configId = c.id;
    for (const key of ['name', 'provider', 'modelName', 'apiKey', 'baseUrl']) $('#settings-form').elements.namedItem(key).value = c[key] || '';
}
async function showProfile() {
    $('#info-title').textContent = state.project.name+' · 账号画像';
    const samples = state.project.verifiedArticles || state.project.profile.articles || [];
    const editorial = state.project.editorial || {};
    const content = $('#info-content'); content.replaceChildren(el('p', 'muted', `依据真实样本分析 · ${samples.length} 份样本`));
    if (state.project.profileWarning) content.append(el('p', 'form-error', state.project.profileWarning));
    if (editorial.domains?.length) {
        content.append(el('h3', '', '账号常写领域'));
        for (const domain of editorial.domains) {
            const row = el('div', 'info-row');
            row.append(el('strong', '', domain.name), el('span', '', domain.sampleTitles.join('、')));
            content.append(row);
        }
    }
    if (!editorial.excludedTitles?.length) {
        for (const [key, label] of Object.entries({ positioning: '账号定位', persona: '人设', audience: '受众', content: '内容', language: '语言', visual: '视觉', emotion: '情绪', structure: '结构', interaction: '互动', conversion: '转化' })) {
            const row = el('div', 'info-row'); row.append(el('strong', '', label), el('span', '', Array.isArray(state.project.profile[key]) ? state.project.profile[key].join(' → ') : state.project.profile[key] || '未知')); content.append(row);
        }
    }
    if (samples.length) {
        content.append(el('h3', '', '分析依据'));
        for (const sample of samples) {
            const metrics = [sample.format || '内容'];
            if (sample.views != null) metrics.push(`浏览 ${sample.views}`);
            if (sample.likes != null) metrics.push(`赞同 ${sample.likes}`);
            if (sample.comments != null) metrics.push(`评论 ${sample.comments}`);
            const row = el('div', 'info-row');
            row.append(el('strong', '', sample.title || '未命名内容'), el('span', '', metrics.join(' · ')));
            content.append(row);
        }
    }
    if (state.project.platform === 'zhihu' && state.project.source?.includes('/people/')) {
        content.append(button('用 GUI Agent 重新分析历史文章', async () => {
            const active = config();
            const id = state.project.id;
            const result = await api('project/refresh', { projectId: id, config: active });
            $('#info-dialog').close();
            await bootstrap();
            await selectProject(id);
            watchJob(result.job.id, 'project', id);
        }, 'secondary'));
    }
    $('#info-dialog').showModal();
}
async function showArtifact(task, artifactId) {
    const result = await AgentClient.post('tasks/get', { taskId: task.id, artifactId });
    const version = task.versions.findIndex(v => v.id === artifactId);
    const material = result.draft;
    $('#info-title').textContent = version >= 0 ? '稿件版本 '+(version+1) : material?.title || '保存的原文';
    $('#info-content').replaceChildren(el('div', 'message-body', typeof material === 'string' ? material : material?.content || JSON.stringify(material)));
    if (!$('#info-dialog').open) $('#info-dialog').showModal();
}
async function showMemory() {
    const project = state.project, task = state.snapshots.get(state.conversation?.id)?.task;
    $('#info-title').textContent = '记忆 · '+project.name;
    const content = $('#info-content'); content.replaceChildren(el('p', 'muted', '对话上下文独立；外部记忆由同一账号的对话共享；项目级静态记忆提供整个创作系统的默认约定。'));
    const [external, staticMemory, context] = await Promise.all([
        AgentClient.post('memory', { accountId: project.accountId }),
        AgentClient.post('memory', { scope: 'project' }),
        task ? AgentClient.post('memory', { scope: 'context', accountId: project.accountId, taskId: task.id }) : Promise.resolve(null)
    ]);
    const section = (title, description) => { const node = el('section', 'memory-section'); node.append(el('h3', '', title), el('p', 'muted', description)); content.append(node); return node; };
    if (context) {
        const node = section('上下文内记忆', '当前对话的要求、近期消息和任务笔记进入上下文；超出预算的历史保留材料指针。');
        for (const rule of Object.values(task.chatRules || {})) node.append(el('div', 'memory-entry', rule.instruction));
        for (const entry of [...context.activeInstructions.map(i => ({ ...i, text: i.instruction })), ...context.notes]) {
            const row = el('div', 'memory-entry', entry.text); if (entry.key) row.append(button('移除', async () => { await AgentClient.post('memory', { scope: 'context', action: 'archive', taskId: task.id, accountId: project.accountId, key: entry.key }); await showMemory(); })); node.append(row);
        }
        memoryEditor(node, '保存对话笔记', async text => { await AgentClient.post('memory', { scope: 'context', action: 'save', taskId: task.id, accountId: project.accountId, text }); });
    }
    const files = section('外部文件记忆 · 指针索引', '模型先读取摘要和指针，需要全文时调用 read_memory。只有明确保存的偏好或接受的稿件会写入。');
    for (const memory of external.items) {
        const row = el('div', 'memory-entry', memory.text);
        row.append(el('span', 'memory-pointer', memory.pointer || memory.id));
        if (memory.kind === 'preference') row.append(button('编辑', () => { editorArea.value = memory.text; editorArea.dataset.key = memory.key; editorArea.focus(); }));
        row.append(button('归档', async () => { await AgentClient.post('memory', { action: 'archive', accountId: project.accountId, memoryId: memory.id }); await showMemory(); })); files.append(row);
    }
    const editorArea = memoryEditor(files, '保存长期偏好', async (text, key) => { await AgentClient.post('memory', { action: 'save', accountId: project.accountId, text, key }); });
    const defaults = section('项目级静态记忆 · 只读', staticMemory.source);
    defaults.append(el('div', 'static-memory', staticMemory.content));
    if (!$('#info-dialog').open) $('#info-dialog').showModal();
}
function memoryEditor(parent, title, save) {
    const form = el('form'); const area = el('textarea'); area.rows = 2; area.required = true; area.maxLength = title.includes('笔记') ? 2000 : 8000; area.setAttribute('aria-label', title);
    const submit = el('button', '', title); submit.type = 'submit'; form.append(area, submit); parent.append(form);
    form.addEventListener('submit', async event => { event.preventDefault(); try { await save(area.value, area.dataset.key); await showMemory(); } catch (error) { notice(error); } });
    return area;
}

$('#model-select').addEventListener('change', e => ConfigManager.setActiveConfig(e.target.value));
$('#new-project').addEventListener('click', () => $('#project-dialog').showModal());
$('#settings-button').addEventListener('click', openSettings);
$('#menu-button').addEventListener('click', () => document.body.classList.toggle('sidebar-open'));
$('#profile-button').addEventListener('click', () => showProfile().catch(notice));
$('#memory-button').addEventListener('click', () => showMemory().catch(notice));
for (const close of document.querySelectorAll('.close-dialog')) close.addEventListener('click', () => close.closest('dialog').close());
for (const cancel of document.querySelectorAll('.cancel-dialog')) cancel.addEventListener('click', () => cancel.closest('dialog').close());
document.addEventListener('pointerdown', event => {
    const menu = $('#project-action-menu');
    if (!menu.hidden && !menu.contains(event.target) && !event.target.closest('.project-more')) closeProjectMenu();
});
document.addEventListener('keydown', event => { if (event.key === 'Escape') closeProjectMenu(); });
$('#project-list').addEventListener('scroll', closeProjectMenu);
window.addEventListener('resize', closeProjectMenu);
$('#rename-project-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget, dialog = form.closest('dialog');
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
        const result = await api('project/rename', { projectId: dialog.dataset.projectId, name: form.elements.name.value });
        if (state.project?.id === result.project.id) {
            state.project = result.project;
            $('#project-title').textContent = result.project.name;
            if (!state.conversation) renderWelcome();
        }
        dialog.close();
        await bootstrap();
    } catch (error) { form.querySelector('.form-error').textContent = error.message; }
    finally { submit.disabled = false; }
});
$('#delete-project-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget, dialog = form.closest('dialog'), id = dialog.dataset.projectId;
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
        await api('project/delete', { projectId: id });
        dialog.close();
        for (const conversation of state.projects.find(p => p.id === id)?.conversations || []) state.snapshots.delete(conversation.id);
        localStorage.removeItem(`xtrans_chat_project_${id}`);
        const deletedSelection = state.project?.id === id;
        if (deletedSelection) {
            state.selection++;
            state.project = null;
            state.conversation = null;
            $('#project-title').textContent = 'X-Transfer';
            $('#conversation-title').textContent = '账号创作空间';
            $('#profile-button').disabled = true;
            $('#memory-button').disabled = true;
            document.body.classList.remove('sidebar-open');
        }
        await bootstrap();
        if (deletedSelection) {
            if (state.projects.length) await selectProject(state.projects[0].id);
            else { renderWelcome(); updateComposer(); rememberSelection(); }
        }
    } catch (error) { form.querySelector('.form-error').textContent = error.message; }
    finally { submit.disabled = false; }
});
$('#config-select').addEventListener('change', e => fillConfig(ConfigManager.getAllConfigs().find(c => c.id === e.target.value)));
$('#add-config').addEventListener('click', () => fillConfig({ id: crypto.randomUUID(), name: '新配置', provider: 'custom' }));
$('#delete-config').addEventListener('click', () => { ConfigManager.deleteConfig($('#settings-form').dataset.configId); openSettings(); models(); });
$('#settings-form').addEventListener('submit', event => {
    event.preventDefault(); ConfigManager.saveConfig({ id: event.currentTarget.dataset.configId, ...Object.fromEntries(new FormData(event.currentTarget)) }); models(); $('#settings-dialog').close(); notice('模型配置已保存');
});
$('#project-form').addEventListener('submit', async event => {
    event.preventDefault(); const form = event.currentTarget; const submit = form.querySelector('[type=submit]');
    try {
        const active = config(); submit.disabled = true; $('#project-form-error').textContent = '';
        const result = await api('project/create', { ...Object.fromEntries(new FormData(form)), config: active });
        form.reset(); $('#project-dialog').close(); await bootstrap(); await selectProject(result.project.id);
        watchJob(result.job.id, 'project', result.project.id);
    } catch (error) { $('#project-form-error').textContent = error.message; }
    finally { submit.disabled = false; }
});
$('#project-form [name=platform]').addEventListener('change', event => {
    $('#project-form [name=strategy]').value = event.target.value === 'zhihu' ? 'gui' : 'auto';
});
let submitting = false;
$('#composer').addEventListener('submit', async event => {
    event.preventDefault(); if (submitting || $('#send-button').disabled) return;
    const text = $('#message-input').value.trim(); if (!text) return;
    submitting = true; $('#send-button').disabled = true; notice('');
    try { await sendTurn({ text, requestId: crypto.randomUUID(), remember: $('#remember').checked }); $('#message-input').value = ''; $('#remember').checked = false; }
    catch (error) { notice(error); }
    finally { submitting = false; updateComposer(); }
});
$('#message-input').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('#composer').requestSubmit(); } });

models();
(async () => {
    try {
        await bootstrap();
        let selection = {}; try { selection = JSON.parse(localStorage.getItem('xtrans_chat_selection') || '{}'); } catch { /* reset malformed selection */ }
        if (state.projects.some(p => p.id === selection.projectId)) await selectProject(selection.projectId, selection.conversationId);
        else if (state.projects.length) await selectProject(state.projects[0].id);
        else renderWelcome();
        for (const project of state.projects) if (project.jobId && project.status !== 'ready') watchJob(project.jobId, 'project', project.id);
    } catch (error) { notice(error); renderWelcome(); }
})();
