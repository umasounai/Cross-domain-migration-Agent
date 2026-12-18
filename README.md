# X-Transfer · 跨领域迁移 Agent

这是一个基于原生 JavaScript ES6 模块化构建的 AI 辅助内容创作与风格迁移系统。它利用多家大语言模型（Gemini / OpenAI / Claude / DeepSeek / 自定义 OpenAI 兼容端）的能力，针对自媒体文章实现「风格指纹提取」「爆款骨架解构」「跨领域文案迁移生成与对话微调」的完整闭环。

> **架构要点**：浏览器保存模型配置，模型请求由本机 Python 后端转发，密钥仅随请求使用，不写入任务或记忆。后端统一管理任务状态、上下文、工具调用、稿件版本和账号记忆。页面需通过 `http://localhost:8010` 访问。

默认页面现为**账号项目 + 多对话工作空间**。左侧每个项目对应一个账号，每个项目可以建立多个独立对话；新建项目会重新分析真实账号样本。已有账号报告自动导入，原三步工作台保留在 `/legacy.html`，已有任务可以继续恢复。

默认工作空间使用 LangGraph 1.3.3 编排创作流程，LangChain 1.6.0 封装业务工具。部署配置、恢复语义与验证记录见 [Agent 运行说明](AGENT_ARCHITECTURE.md)。

## 核心流程

```mermaid
flowchart TD
    P[新建账号项目] --> S[采集或导入真实样本]
    S --> A[分析账号画像]
    A --> C[项目内新建多个独立对话]
    C --> U[Supervisor 识别意图]
    U -->|普通对话或检索问答| Q[按需工具和直接回复]
    U -->|创作| R[研究 / 结构 / Persona 按需并行]
    R --> B[Context Builder 与大纲]
    B --> W[Writer]
    W --> E[Evaluator]
    E -->|有可定位的问题| V[定向修订，最多两轮]
    V --> E
    E -->|可交付或达到上限| H[等待人工复审]
    H -->|修改| U
    H -->|接受此稿| M[保存本次创作记忆]
```

- **账号与对话**：账号画像和外部记忆在同项目内共享；对话历史、笔记、稿件版本和检查点独立。左侧账号项目可重命名、置顶或删除；刷新后恢复上次对话，后台执行不依赖页面保持打开。
- **项目命名与知乎画像**：项目显示为“账号名-平台”。知乎 GUI 画像采集扫描文章列表的不同位置，选取最多 10 篇并核对作者，合并该账号已保存的有效原文。账号画像会列出各领域及支持该判断的文章，可从原入口重新采集。
- **选题发现**：泛问适合账号的选题时，按有文章依据的领域分别搜索具体事件，并按相关性过滤结果。选题阶段返回带来源的线索，写稿需要时再到发布方核实原文。
- **按需工具**：账号风格分析、参考解构、帖子发现、原文读取、热点搜索、记忆索引、记忆正文、材料读取和明确约束检查。同一注册表供模型原生调用和 MCP 使用。
- **反思与复核**：写稿、评审、修订共用与当前主题最相关的账号样本，比较开头、论证和收束。生成初稿后自动评审和修订使用已取得的证据。事实无法证实时弱化、删除或标为待确认。自动修订最多两轮。
- **聊天界面**：浅色布局，工具和复核摘要默认折叠；展开查看“发现的问题 → 修改内容 → 复核结果”和版本对比。展示执行摘要，不展示模型内部思维链。
- **三层记忆**：LangGraph 工作记忆、已接受稿件与反馈组成的情景记忆、长期风格和偏好。账号记忆用 BM25、向量召回和 RRF 排序，模型按需读取完整正文。右上角“记忆”保留原入口，项目默认约定继续读取 [静态记忆文件](memory/PROJECT_MEMORY.md)。
- **原文检索与来源**：账号历史样本、抓取原文和已解构的参考正文自动分块入库；Agent 可按需检索相关片段。正文的 `[资料1]` 等标记对应下方“参考来源”，可展开查看片段、原文位置和保存的完整材料。同账号对话共享资料，账号之间隔离。
- **真实采集**：知乎支持常规、GUI、视觉模式；公开新闻网页支持正文提取与 GUI 兜底，小红书和公众号单帖常规读取失败也可尝试浏览器。Agent 可按“搜索 → 阅读原文 → 换来源或继续搜索”获取依据。GUI 默认连接当前 Edge 或 Chrome，不再启动独立 Chromium。首次使用需在默认浏览器的 `edge://inspect/#remote-debugging` 或 `chrome://inspect/#remote-debugging` 中允许远程调试；浏览器会询问是否允许连接。若默认浏览器不是 Edge/Chrome，可用 `XTRANSFER_BROWSER_CDP_CHANNEL=msedge` 或 `chrome` 指定。

## 🏗 架构设计

原生 ES Module 前端 + Python 后端。默认入口为 `index.html`、`chat.css` 和 `src/ui/ChatApp.js`；后端 `workspace.py` 管理账号项目和对话入口，`graph.py` 编排创作和人工复审，`runtime.py` 保留原有模型适配、工具续接和稿件事务。原三步页面保留以下模块用于兼容：

### 创作记忆与验证

本地默认执行 BM25 和子词向量混合检索。需要语义召回时，可配置 OpenAI 兼容的嵌入端点：

- `XTRANSFER_EMBEDDING_BASE_URL` 和 `XTRANSFER_EMBEDDING_MODEL` 用于启用该端点。
- `XTRANSFER_EMBEDDING_API_KEY` 用于端点认证。启用后会向端点发送检索词和压缩后的记忆摘要。

在聊天中勾选“记为账号长期偏好”，或发送 `设置长期偏好[标题]：标题使用问句`。用相同键更新已有偏好，也可发送 `忘记长期偏好[标题]`。本轮限定语不跨任务保存。“接受此稿”使用原有按钮保存这次创作案例；要求修改时继续发送消息。

```bash
.venv/bin/python -m pip check
LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python -m pytest -q
```

浏览器端到端测试需要可用的 Playwright Chromium 与本机回环端口。测试使用本地模拟模型和网页，运行结果及性能测量见 [验证记录](AGENT_ARCHITECTURE.md#实施与验证)。

### 前端 · 核心层 (`src/core/`)
- **`LLMService.js` / `AgentClient.js`** — 前端模型分析与任务操作客户端，统一通过本机后端管理上下文和模型请求；搜索作为显式业务工具执行。
- **`ConfigManager.js`** — 集中管理各模型的 API Key / 配置，序列化读写 `localStorage`。核心 API：`getActiveConfig()`、`saveConfig()`、`deleteConfig()`、`loadConfigs()`。
- **`ProfileManager.js`** — 管理已保存的风格指纹报告，优先走后端（`/api/*` → 落盘 `style_extraction/`），失败时自动降级到 `localStorage`。
- **`JsonUtils.js`** — 大模型 JSON 输出的解析/清洗工具。

### 前端 · 工作流层 (`src/workflow/`)
- **`ContentWorkflowEngine.js`** — 核心业务编排层，维护当前生成状态，协调下列子模块；不直接做网络与 DOM 操作。
- **`StyleExtractor.js`** — 第一步风格指纹提取（链接抓取或代表帖子）。
- **`ViralAnalyzer.js`** — 第二步爆款骨架解构。
- **`TopicExplorer.js`** — 热点话题推荐与话题内容/实时搜索。
- **`ContentGenerator.js`** — 第三步初稿生成、自检反思、润色、对话微调。
- **`SkillAService.js`** — 对接后端 Skill A（小红书抓取 + 热点筛选）增强入口。

### 前端 · 数据与交互层
- **`src/data/PromptLibrary.js`** — 静态数据层，存放 Prompt 预设与示例字典。
- **`src/ui/UIController.js`** — 监听 DOM 事件、渲染内容、绑定用户输入到业务模块。
- **`app.js`** — 入口，装配 `ContentWorkflowEngine` 与 `UIController`。

### 后端 (`backend/`)
- **`app.py`** — 自定义 HTTP 服务（静态资源 + `/api/*`），默认端口 `8010`。
- **`services/`** — `llm_client`、`profile_store`（报告落盘）、`skill_a_service`、`topic_news`（实时热点搜索）、`wechat_crawler`、`zhihu_crawler`。
- **`settings.py`** — 端口、存储目录、MediaCrawler / TrendRadar 目录解析。

## 📋 技术规格 (Specifications)
- **运行环境**：现代 Chrome / Safari 浏览器 + 本机 Python 3。
- **模型渠道**：Gemini、OpenAI、Anthropic (Claude)、DeepSeek、Custom（OpenAI 兼容端）。首次使用须在「⚙️ API 设置」中填入有效 API Key 并保存（本版本已移除本地模拟器，无 Key 无法生成）。
- **持久化**：项目、对话、消息、报告、稿件和执行检查点写入 `agent_data/agent.sqlite3`；外部记忆正文在 `agent_data/memory/`。旧风格报告仍在 `style_extraction/`，自动映射为已有项目。

## 🚀 启动与运行

### macOS / Linux
```bash
# 1) 安装后端依赖（建议在虚拟环境中）
python3 -m pip install -r requirements.txt

# 2) 启动本地服务
python3 server.py

# 3) 浏览器访问
open http://localhost:8010
```

### Windows 一键安装 / 启动
仓库已把 Skill A 依赖的外部源码放入 `content_crawling/media_crawler` 与 `trend_tracking/trend_radar`。首次在 PowerShell 中运行：

```powershell
.\setup_all.ps1
.\start.ps1
```

然后打开 `http://localhost:8010`。若 PowerShell 不允许执行脚本，可先临时放开：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\setup_all.ps1
.\start.ps1
```

> 进入页面后，先在「⚙️ API 设置」里配置并保存 API Key，再开始使用。

### 近期选题的网页搜索

从[博查开放平台](https://open.bochaai.com/)取得 Web Search 的 API Key，在项目根目录的 `.env.local` 中添加 `BOCHA_API_KEY=你的密钥`，或在启动后端与 MCP 服务的环境中设置同名变量。

进入账号项目后，可以问「按我的账号定位，找几个近期可以写的选题」。Agent 会按受众、场景和具体问题搜索近 7 天的网页，线索不足时扩大到近 30 天，返回来源链接、摘要和可取得的发布日期。旧工作台的推荐话题和 MCP 的 `search_trends` 共用此搜索。博查未配置或不可用时，会尝试新闻 RSS。

## 🌐 分享给他人（Cloudflare Tunnel）

无需服务器，即可把你本机正在运行的完整服务（含抓取 / 热点）通过一个公网 https 网址分享出去，别人打开网址即可使用，且各自使用各自的 API Key。

```bash
# 一次性安装
brew install cloudflared
```

然后双击项目根目录的 `share.command`（或终端运行 `./share.command`）。脚本会启动本地服务并创建隧道，打印出一个 `https://xxxx.trycloudflare.com` 网址，发给别人即可访问；关闭窗口即下线。

**注意事项：**
- 需保持你的电脑开机且脚本运行，合盖休眠 = 网站下线。
- 快速隧道网址每次都会变；需要固定网址可改用 Cloudflare 命名隧道（需账号 + 域名）。
- 拿到网址者可使用你机器上的后端（触发抓取、读写本地报告），**仅分享给信任的人**，必要时用 Cloudflare Access 加访问密码。
- 访客生成文章用的是各自浏览器里填写的 Key，不消耗你的额度。
- 网页搜索使用服务端的 `BOCHA_API_KEY`，访客发起的搜索也会计入该密钥的额度。

## 🧩 Skill A 本地增强入口

Skill A 把本项目与两个外部工具连接起来：
- **MediaCrawler**：提取小红书爆款帖子正文，也可从目标账号主页少量提取 1-3 篇作为风格样本。
- **TrendRadar**：为显式传入 `runTrendradar: true` 的旧工作流补充本地热点库。

公众号与知乎的链接分析分别由后端 `wechat_crawler` / `zhihu_crawler` 处理。运行时优先读取环境变量，否则回退到项目内目录：

```bash
export MEDIACRAWLER_DIR=/path/to/MediaCrawler        # 默认 content_crawling/media_crawler
export TRENDRADAR_DIR=/path/to/TrendRadar            # 默认 trend_tracking/trend_radar
```

### 首次使用小红书 / 知乎抓取
这些抓取依赖浏览器登录态，首次可能弹出浏览器或二维码登录（**在运行服务的本机上完成**，远端访客无法扫码）：
1. 启动服务（`python3 server.py` 或 `.\start.ps1`）。
2. 页面中填入链接并运行。
3. 如弹出二维码，用对应 App 扫码登录。
4. 登录态保存在本地运行目录，**不要上传到 GitHub**。

为降低风险，Skill A 默认策略：
- 爆款帖子：抓正文。
- 爆款评论：默认不抓；可勾选少量抓取一级评论。
- 账号主页：可选，默认只抓 1-3 篇作为风格样本。
- 二级评论、批量大规模抓取：不启用。

## 📦 上传 / 打包注意事项
请只上传源码与配置说明，不要上传运行时生成的敏感或大文件：
- 不要上传 `browser_data/`（含登录态）、`data/`、`output/`（爬取与热点结果）。
- 不要上传 `.venv/`、`style_extraction/`（本地报告）及任何 API Key。

`.gitignore` 已默认排除上述目录。

## 🛠 开发扩展
- **新增聊天 UI 交互**：修改 `src/ui/ChatApp.js` 与 `chat.css`；兼容工作台使用 `src/ui/UIController.js`。
- **新增 AI 工作流或工具**：扩展 `backend/agent/workspace.py`、`runtime.py` 与 `tools.py`，MCP 包装保持同一契约。
- **新增大模型渠道**：在 `backend/agent/model.py` 增加消息、工具调用与返回结果适配，并在「API 设置」下拉中加入选项。
