# X-Transfer · 跨领域迁移 Agent

这是一个基于原生 JavaScript ES6 模块化构建的 AI 辅助内容创作与风格迁移系统。它利用多家大语言模型（Gemini / OpenAI / Claude / DeepSeek / 自定义 OpenAI 兼容端）的能力，针对自媒体文章实现「风格指纹提取」「爆款骨架解构」「跨领域文案迁移生成与对话微调」的完整闭环。

> **架构要点**：大模型调用由浏览器**直连厂商 API**（密钥仅存在你自己浏览器的 `localStorage`，不经过服务器）；抓取、实时热点、报告落盘等功能由随项目自带的 **Python 后端**提供。页面使用 ES 模块，需通过本地服务（`http://localhost:8010`）访问，不能直接以 `file://` 双击打开。

## 🔄 核心功能流程 (Core Workflow)

系统通过三步闭回环工作流，将外部爆款文案的流量密码自适应迁移到你的个人定位账号中：

```mermaid
graph TD
    A[第一步：提取风格指纹] -->|分析并保存10维画像| B[第二步：解构爆款骨架 / 选热点话题]
    B -->|提炼Hook与叙事结构 或 锁定话题| C[第三步：自适应生成与对话微调]
    C -->|AI 闭环反思润色| D[成品展示]
    D -->|用户输入微调指令| E[多轮对话精修]
    E -->|更新成品| D
```

### 第一步：🧬 提取“风格指纹” (Style Fingerprint)
- **核心目标**：提取并量化你账号的专属表达风格。
- **「账号风格分析」标签**（链接分析与代表帖子分析合二为一）：先选择**账号平台**（知乎 / 小红书 / 公众号），然后二选一：
  - *通过链接分析*：填入对应平台的账号主页 / 文章链接（或公众号名称），后端抓取代表内容并分析。
  - *通过代表帖子分析*：在“或 · 直接通过代表帖子分析”区域粘贴 1~3 篇代表作并填写账号定位，无需联网抓取。
  - 小红书走专用面板（主页链接 + 手动样本二合一）。
- **「保存的报告」标签**：从后端 `style_extraction/` 目录加载此前分析好的历史风格，避免重复消耗 Token。
- **输出结果**：包含「定位、人设、受众、内容、语言、视觉、情绪、结构、互动、转化」10 个维度的特征模型。

### 第二步：🦴 解构“爆款骨架” / 选热点话题
- **「手动粘贴」**：粘贴外部爆款文章正文，或填写小红书 / 知乎爆款链接，提取「核心 Hook 技巧、情绪递进脉络、黄金内容结构、流量驱动因素」骨架（右侧展示骨架结果）。
- **「账号热点话题」**：根据风格指纹自动推荐相关热点，也可手动搜索或输入**自定义话题**；点开某话题后可：
  - **围绕该话题生成**：不套骨架，直接围绕话题创作。
  - **结合爆款骨架与该话题生成**：仅在你已在“手动粘贴”里提取过爆款骨架时才出现，用已有骨架 + 该话题生成。
  - 该页面不展示爆款骨架输出框。

### 第三步：🔮 自适应生成与智能微调
- **可编辑的转化配置**：公众号定位、目标主题、热点内容、个性化观点/案例素材、微调语气设置，均为可修改文本框，会随前两步自动预填，也可手动调整。
- **Agent 闭环生成**：阶段 1 生成自适应仿写初稿 → 阶段 2 自检反思 → 阶段 3 抛光润色，输出到「成品展示」。点击「生成」后页面会自动滚动到下方成品区。
- **对话式微调**：在右侧「智能微调对话框」用自然语言指令（如“第一段更有悬念”“字数减半”“多加点 Emoji”）多轮迭代精修，实时更新成品。

## 🏗 架构设计

纯前端 ES Module 架构 + 轻量 Python 后端。前端按职责拆分为以下模块：

### 前端 · 核心层 (`src/core/`)
- **`LLMService.js`** — 封装大模型 API 网络请求（`fetch`）与错误处理，按当前 Provider 动态切换网关；对外仅暴露 `callLLM()`，并提供 `supportsNativeWebSearch()` 判断厂商是否支持原生联网搜索。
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
- **持久化**：分析报告优先写入项目本地 `style_extraction/` 目录的 JSON 文件，并以 `localStorage` 作为降级缓存。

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

## 🧩 Skill A 本地增强入口

Skill A 把本项目与两个外部工具连接起来：
- **MediaCrawler**：提取小红书爆款帖子正文，也可从目标账号主页少量提取 1-3 篇作为风格样本。
- **TrendRadar**：读取热点库，并按目标赛道、爆款文本、账号样本做相关性筛选。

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
- **新增 UI 交互**：修改 `src/ui/UIController.js`。
- **新增 AI 工作流**：在 `src/workflow/` 下扩展对应子模块，并在 `ContentWorkflowEngine` 中编排、在 UI 中绑定。
- **新增大模型渠道**：在 `src/core/LLMService.js` 的 `callLLM` 中增加对应网关逻辑，并在「API 设置」下拉中加入选项。
