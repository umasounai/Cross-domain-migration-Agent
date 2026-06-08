# AI Production Web App

这是一个基于原生 JavaScript ES6 模块化构建的 AI 辅助内容创作与风格迁移系统。项目旨在通过灵活、高内聚、低耦合的架构，利用多模型（Gemini / OpenAI / Claude 等）的大语言模型能力，实现针对自媒体文章的「风格指纹提取」、「爆款骨架解构」以及「跨领域文案迁移」等复杂生成流程。

## 🔄 核心功能流程 (Core Workflow)

系统通过三步闭回环工作流，将外部爆款文案的流量密码自适应迁移至您的个人定位账号中：

```mermaid
graph TD
    A[第一步：提取风格指纹] -->|分析并保存10维画像| B[第二步：解构爆款骨架]
    B -->|提炼Hook与叙事结构| C[第三步：自适应生成与对话微调]
    C -->|AI 闭环反思润色| D[初版成品输出]
    D -->|用户输入微调指令| E[多轮对话精修]
    E -->|更新成品| D
```

1. **第一步：🧬 提取“风格指纹” (Style Fingerprint)**
   - **核心目标**: 提取并量化您账号的专属表达风格。
   - **输入途径**: 
     - *手动输入*: 粘贴 1~3 篇您的代表作，并指定账号定位。
     - *公众号搜索*: 输入公众号名称，系统回忆其发帖调性并模拟推文进行分析。
     - *保存的报告*: 直接从本地磁盘 (`style_extraction/`) 加载此前分析好的历史风格，避免重复消耗 Token。
   - **输出结果**: 提炼出包含“核心人设、目标受众、语言特色、视觉排版、情绪价值、常用结构”等 10 个维度的特征模型。

2. **第二步：🦴 解构“爆款骨架” (Viral Skeleton)**
   - **核心目标**: 剥离具体行业细节，把他人爆款文案解构为高传播力的抽象骨架。
   - **输入途径**:
     - *手动粘贴*: 直接粘贴外部爆款文章或口播文案。
     - *账号关联热点*: 系统根据您的“风格指纹”自动推荐 10 个流量热点话题，或支持您手动输入任意话题进行背景与爆款样本检索。
   - **输出结果**: 提炼出“核心 Hook 技巧、情绪递进脉络、黄金内容结构、流量驱动因素”等核心逻辑。

3. **第三步：🔮 自适应生成与智能微调 (Generation & Smart Refinement)**
   - **自适应配置**: 继承前面的风格与骨架，您可以进一步注入个性化观点/案例，或者微调语气强度。
   - **Agent 闭环生成**: 
     - *阶段 1*: AI 融合风格指纹、爆款骨架与新话题，生成自适应仿写初稿。
     - *阶段 2 (自检反思)*: AI 闭环反思机制根据博主风格与排版规范，自动审查并打出批判性修改意见。
     - *阶段 3 (抛光润色)*: AI 根据反思意见自动精雕细琢，输出首版高品质成品。
   - **对话式微调**: 
     - 在右侧的 **“智能微调对话框”** 中，您可以通过自然的对话指令（如 *“把第一段写得更有悬念”*、*“字数减少一半”*、*“多加点Emoji表情符号”*）与 AI Copilot 交互。
     - 每次发送微调指令，系统会立即在现有文章基础上进行针对性修改并更新左侧的推文成品展示，支持多轮交互迭代调优。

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
1. 拉取项目及第三方子模块：
   ```bash
   git clone --recurse-submodules https://github.com/umasounai/Cross-domain-migration-Agent.git
   cd Cross-domain-migration-Agent
   ```

   如果你已经 clone 过项目，但没有拉取子模块，执行：
   ```bash
   git submodule update --init --recursive
   ```

2. 安装第三方本地数据源依赖。

   本项目的 Skill A 本地增强管线依赖两个第三方开源项目：
   - `third_party/MediaCrawler`：用于少量抓取小红书爆款笔记与账号样本。
   - `third_party/TrendRadar`：用于读取实时热点弹药库。

   进入两个子项目目录，按各自 README 完成 Python/uv 环境安装。若使用 uv，通常为：
   ```bash
   cd third_party/MediaCrawler
   uv sync

   cd ../TrendRadar
   uv sync
   ```

3. 应用 MediaCrawler 小红书登录兼容补丁。

   该补丁用于兼容已登录状态检测、登录按钮选择器变化和二维码入口异常，避免重复扫码或卡在登录按钮 XPath 上。
   在项目根目录执行：
   ```bash
   git apply patches/mediacrawler-xhs-login.patch
   ```

4. 启动主项目后端：
   ```bash
   python3 server.py
   ```
5. 浏览器访问：**`http://localhost:8008`**
6. 首次进入请在“设置”面板中填入有效的 API Key 并保存，随后即可正常使用。

### Skill A 本地增强配置

默认情况下，后端会从项目内的子模块目录读取两个本地数据源：

```text
third_party/MediaCrawler
third_party/TrendRadar
```

如果你希望使用自己电脑上已经调试好的外部项目路径，可以用环境变量覆盖：

```powershell
$env:MEDIACRAWLER_DIR="C:\path\to\MediaCrawler"
$env:TRENDRADAR_DIR="C:\path\to\TrendRadar"
python server.py
```

不要提交以下本地运行产物：
- `third_party/MediaCrawler/.venv`
- `third_party/MediaCrawler/browser_data`
- `third_party/MediaCrawler/data`
- `third_party/MediaCrawler/cache`
- `third_party/TrendRadar/.venv`
- `third_party/TrendRadar/output`
- 任何 API Key、Cookie、登录态或本地数据库缓存。

许可证提醒：
- MediaCrawler 使用非商业学习许可证，仅适合学习研究和低频测试场景。
- TrendRadar 使用 GPLv3。通过 Git submodule 引用可以保留其独立仓库和许可证边界。

## 🛠 开发扩展
如果你希望为该项目新增功能：
- **新增 UI 特效**：请修改 `src/ui/UIController.js`。
- **新增 AI 工作流**：请在 `ContentWorkflowEngine` 中扩写管线，并增加相应的 UI 按钮绑定。
- **新增大模型渠道支持**：请在 `LLMService.js` 中的 `callLLM` 增加对应的网关逻辑。
