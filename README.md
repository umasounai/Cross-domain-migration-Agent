# AI Production Web App

这是一个基于原生 JavaScript ES6 模块化构建的 AI 辅助内容创作与风格迁移系统。项目旨在通过灵活、高内聚、低耦合的架构，利用多模型（Gemini / OpenAI / Claude 等）的大语言模型能力，实现针对自媒体文章的「风格指纹提取」、「爆款骨架解构」以及「跨领域文案迁移」等复杂生成流程。

## 🔄 核心功能流程 (Core Workflow)

系统通过三步闭回环工作流，将外部爆款文案的流量密码自适应迁移至您的个人定位账号中：

```mermaid
graph TD
    A[第一步：账号信息提取] -->|小红书/公众号/知乎风格画像| B[第二步：热点搜索与小红书帖子结构分析]
    B -->|提炼热点、Hook与叙事结构| C[第三步：成果展示与用户指令微调]
    C -->|AI 闭环反思润色| D[初版成品输出]
    D -->|用户输入微调指令| E[多轮对话精修]
    E -->|更新成品| D
```

1. **第一步：🧬 账号信息提取 (Account Profile)**
   - **核心目标**: 提取并量化目标账号的专属表达风格，保留目标赛道作为后续热点筛选和文案迁移的约束。
   - **输入途径**: 
     - *小红书账号主页*: 输入账号主页链接，系统少量提取主页可见互动热度更高的 1~3 篇帖子作为风格样本。
     - *公众号搜索*: 输入公众号名称或文章链接，系统提取/模拟其发帖调性并进行分析。
     - *知乎/手动输入*: 暂可粘贴 1~3 篇知乎回答或代表作，并指定账号定位。
     - *保存的报告*: 直接从本地磁盘 (`style_extraction/`) 加载此前分析好的历史风格，避免重复消耗 Token。
   - **输出结果**: 提炼出包含“核心人设、目标受众、语言特色、视觉排版、情绪价值、常用结构”等 10 个维度的特征模型。

2. **第二步：🦴 热点搜索与小红书帖子结构分析**
   - **核心目标**: 先找到目标赛道相关热点，再把小红书仿写帖子解构为高传播力的抽象骨架。
   - **输入途径**:
     - *小红书帖子链接/手动粘贴*: 抽取或粘贴仿写帖子的标题和正文，分析 Hook、情绪递进和正文结构。
     - *热点搜索*: 使用网络搜索和 TrendRadar 本地热点库，按目标赛道、账号样本、帖子内容做相关性筛选。
   - **输出结果**: 提炼出“核心 Hook 技巧、情绪递进脉络、黄金内容结构、流量驱动因素”等核心逻辑。

3. **第三步：🔮 成果展示与用户指令微调**
   - **自适应配置**: 继承前面的风格与骨架，您可以进一步注入个性化观点/案例，或者微调语气强度。
   - **Agent 闭环生成**: 
     - *阶段 1*: AI 融合风格指纹、爆款骨架与新话题，生成自适应仿写初稿。
     - *阶段 2 (自检反思)*: AI 闭环反思机制根据博主风格与排版规范，自动审查并打出批判性修改意见。
     - *阶段 3 (抛光润色)*: AI 根据反思意见自动精雕细琢，输出首版高品质成品。
   - **对话式微调**: 
     - 在右侧的 **“智能微调对话框”** 中，您可以通过自然的对话指令（如 *“把第一段写得更有悬念”*、*“字数减少一半”*、*“多加点Emoji表情符号”*）与 AI Copilot 交互。
     - 每次发送微调指令，系统会立即在现有文章基础上进行针对性修改并更新左侧的推文成品展示，支持多轮交互迭代调优。

## 👥 当前分工

- **王潇瑶**：前端展示 + 公众号账户提取。
- **王喆平**：小红书账户风格提取 + 小红书帖子提取。
- **刘语涵**：调研报告 + 大纲。

## 🏗 架构设计

项目采用纯粹的 ES Module 前端架构，为了保证彻底的信息隐藏（Information Hiding）与模块边界清晰，整个系统的功能被严格拆分为 5 个核心模块。每个模块都具备清晰的“模块契约”与精简的 Public API。

---

### 1. 核心流程引擎：`ContentWorkflowEngine`
**路径:** `src/workflow/ContentWorkflowEngine.js`

这是应用的核心业务逻辑层。
- **职责:** 协调整个 AI 内容生成管线，包括提取用户风格（Style Fingerprint）、解构爆款文案骨架（Viral Skeleton）、生成初稿、自我批判以及最终的排版润色。
- **依赖:** 负责调用 `PromptLibrary` 获取数据模板，调用 `LLMService` 发起网络请求，并在内部维护当前的生成状态（State）。不涉及任何底层网络与 DOM 交互。
- **核心 API:** `extractStyle()`, `decomposeViralSkeleton()`, `generateInitialDraft()`, `runSelfCritique()`, `polishDraft()`。

### 2. 网络层：`LLMService`
**路径:** `src/core/LLMService.js`

- **职责:** 封装所有底层的大语言模型 API 网络请求（`fetch`）与错误处理机制。
- **特性:** 动态根据当前选择的提供商（Provider）切换网关，同时对外部业务层完全隐藏如请求头鉴权、Payload 构造等技术细节。
- **核心 API:** 仅暴露 `callLLM(prompt, systemInstruction)`。

### 3. 配置管理器：`ConfigManager`
**路径:** `src/core/ConfigManager.js`

- **职责:** 集中管理系统中各种大语言模型 API Key 与配置项的状态，负责向 localStorage 进行序列化读取、保存和持久化同步。
- **核心 API:** `getActiveConfig()`, `saveConfig()`, `deleteConfig()`, `loadConfigs()`。

### 4. 报告管理器：`ProfileManager`
**路径:** `src/core/ProfileManager.js`

- **职责:** 管理用户已提取并保存的 10 维度账号风格指纹报告的持久化生命周期，负责向 localStorage 进行序列化读取、保存、更新和删除。
- **核心 API:** `getAllProfiles()`, `saveProfile(profileObj)`, `deleteProfile(id)`, `getProfileById(id)`。

### 5. 数据字典库：`PromptLibrary`
**路径:** `src/data/PromptLibrary.js`

- **职责:** 作为纯粹的静态数据提供层，存放系统中所有的 Prompt 预设、默认账号模板库以及示例展示用的话题字典。

### 6. 交互控制器：`UIController`
**路径:** `src/ui/UIController.js`

- **职责:** 负责监听 DOM 事件、渲染 Markdown 内容、更新加载状态指示器，以及将用户的输入绑定到核心业务模块。

## 📋 技术规格 (Specifications)
- **前端环境:** 现代 Chrome, Safari 浏览器。
- **持久化方案:** 自动读取与写入项目本地目录 `/style_extraction/` 下的 JSON 文件，同时支持 LocalStorage 降级双险设计。
- **通信与计算:** 核心风格分析与提取步骤通过 Python 后端直接转发和保存至磁盘，提供极高的稳定度。

## 🚀 启动与运行
1. 安装 Python 后端依赖：
   ```bash
   python -m pip install -r requirements.txt
   ```
2. 本项目配有定制的本地后端。运行以下命令启动服务：
   ```bash
   python server.py
   ```
3. 浏览器访问：**`http://localhost:8010`**
4. 首次进入请在“设置”面板中填入有效的 API Key 并保存，随后即可正常使用。

### Windows 一键安装/启动
本仓库已经把 Skill A 依赖的两个开源项目源码放入 `third_party/`：

```text
third_party/MediaCrawler
third_party/TrendRadar
```

首次下载后，在 PowerShell 中运行：

```powershell
.\setup_all.ps1
.\start.ps1
```

然后打开：

```text
http://localhost:8010
```

如果 PowerShell 不允许执行脚本，可以临时执行：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\setup_all.ps1
.\start.ps1
```

## Skill A 本地增强入口
第一步顶部的“一键 Skill A”会把本项目和两个外部工具连接起来：
- **MediaCrawler**：用于提取小红书爆款帖子正文，也可从目标账号主页少量提取 1-3 篇帖子作为风格样本。
- **TrendRadar**：用于读取热点库，并按目标赛道、爆款文本、账号样本做相关性筛选。

运行时优先读取环境变量：
```bash
set MEDIACRAWLER_DIR=C:\path\to\MediaCrawler
set TRENDRADAR_DIR=C:\path\to\TrendRadar
```

如果没有配置环境变量，后端会尝试读取项目内的：
```text
third_party/MediaCrawler
third_party/TrendRadar
```

在本机开发环境中，后端也兼容当前桌面路径下已有的两个项目目录。

### 首次使用小红书抓取
MediaCrawler 使用浏览器登录态。首次抓取小红书时可能会弹出浏览器或二维码登录：

1. 运行 `.\start.ps1`。
2. 页面里输入小红书爆款链接，点击运行 Skill A。
3. 如果弹出登录二维码，请用小红书扫码。
4. 登录态会保存在本地运行目录中，不要上传到 GitHub。

为了降低风险，Skill A 默认策略是：
- 爆款帖子：抓正文。
- 爆款评论：默认不抓；可勾选“少量抓取爆款一级评论”，最多抓少量一级评论。
- 账号主页：可选，默认只抓 1-3 篇帖子作为风格样本。
- 二级评论、批量主页大规模抓取：不启用。

Skill A 的完整流程：
1. 输入爆款笔记链接，或粘贴爆款兜底文本。
2. 可选输入目标账号主页链接；不填则使用手动账号样本或基础人设。
3. MediaCrawler 抽取爆款正文和少量账号样本。
4. TrendRadar 读取热点候选，并按目标赛道/账号样本/爆款内容筛选相关热点。
5. 大模型提炼账号风格指纹、爆款传播骨架和 3 个跨领域迁移方向。
6. 用户选择一个迁移方向后，进入第三步生成与微调。

## 上传注意事项
请上传源码和配置说明，不要上传运行时生成的敏感或大文件：

- 不要上传 `browser_data/`，里面可能包含登录态。
- 不要上传 `data/` 和 `output/`，里面是爬取结果和热点运行结果。
- 不要上传 `.venv/`。
- 不要上传任何 API Key。

本项目 `.gitignore` 已经默认排除了这些目录。

## 🛠 开发扩展
如果你希望为该项目新增功能：
- **新增 UI 特效**：请修改 `src/ui/UIController.js`。
- **新增 AI 工作流**：请在 `ContentWorkflowEngine` 中扩写管线，并增加相应的 UI 按钮绑定。
- **新增大模型渠道支持**：请在 `LLMService.js` 中的 `callLLM` 增加对应的网关逻辑。
