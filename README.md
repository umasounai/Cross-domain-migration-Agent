# Cross-domain Migration Agent

这是一个面向内容创作者的“跨领域迁移 Agent”本地演示项目。

核心目标是把一篇其他赛道的爆款内容拆成可复用的传播骨架，再结合目标账号的人设、目标赛道热点和用户微调指令，生成一篇新的原创内容。

项目当前重点完成的是 Skill A：账号信息提取、小红书爆款帖子提取、热点筛选、前置结构化分析。

## 功能流程

### 第一步：账号信息提取

输入：

- 目标赛道，例如 `旅游攻略/本地生活`
- 小红书账号主页链接，可选
- 手动账号样本，可选
- 期望语气，可选

系统会优先尝试：

1. 用 MediaCrawler 打开账号主页。
2. 点击主页可见帖子卡片，拿到带 `xsec_token` 的真实帖子链接。
3. 优先少量提取主页帖子正文，默认最多 2 篇，作为账号风格样本。
4. 如果正文提取失败，不再用纯标题冒充正文样本；用户可以粘贴 1-3 篇代表作作为兜底。
5. 用大模型提炼账号风格指纹，包括定位、人设、受众痛点、标题习惯、正文节奏、互动方式等。

第一步输出会进入主工作流的 `profileForWorkflow`，用于第三步生成时控制人设、语气和段落节奏。

### 第二步：热点搜索与小红书帖子结构分析

输入：

- 小红书爆款帖子链接，或手动粘贴爆款正文
- 是否抓取少量一级评论
- 是否更新 TrendRadar 热点库
- 第一阶段得到的账号画像

系统会执行：

1. 用 MediaCrawler 提取小红书帖子标题和正文。
2. 按帖子 `note_id` 精确匹配正文和评论，避免同一天 JSON 文件里不同帖子的评论串台。
3. 对爆款帖子做“剥肉留骨”分析：Hook、核心冲突、情绪曲线、正文结构、可复用公式。
4. 从 TrendRadar 本地热点库读取候选热点。
5. 自动调用网页搜索作为兜底，按目标赛道筛选强相关热点。
6. 如果外部搜索不可用，会启用明确标注的“目标赛道备用话题”，避免空白或乱蹭热点。
7. 生成 3 个跨领域迁移方向。

第二步输出会进入主工作流的 `skeletonForWorkflow` 和 `topicOptions`：

- 爆款骨架进入第三步的 Hook、情绪曲线和正文结构。
- 热点进入迁移方向的 `used_trend` 和 `content_angle`。
- 用户选择某个迁移方向后，热点和正文展开建议会自动写入第三步的个性化素材框。

### 第三步：成果展示与用户指令微调

输入：

- 第一步账号风格指纹
- 第二步爆款骨架
- 第二步选中的迁移方向和热点
- 用户额外补充的观点、案例或微调指令

系统会执行：

1. 生成初稿。
2. 进行一次 Agent 自检反思。
3. 根据反思意见润色成品。
4. 支持用户继续用自然语言微调，例如“更像小红书一点”“标题再扎心一点”“字数减半”。

## 目录结构

```text
.
├─ index.html
├─ style.css
├─ server.py
├─ skill_a_service.py
├─ setup_all.ps1
├─ start.ps1
├─ requirements.txt
├─ src/
│  ├─ core/
│  ├─ data/
│  ├─ ui/
│  └─ workflow/
└─ third_party/
   ├─ MediaCrawler/
   └─ TrendRadar/
```

第三方项目：

- `third_party/MediaCrawler`：来自 `NanmiCoder/MediaCrawler`，用于小红书帖子、评论和主页样本提取。
- `third_party/TrendRadar`：来自 `sansan0/TrendRadar`，用于本地热点库读取和更新。

请遵守两个第三方项目各自的许可证和使用声明。本项目只用于课程展示、学习和研究，不建议进行大规模抓取。

## 本地启动

### 环境要求

- Windows 10/11
- Python 3.10 或更高版本
- PowerShell
- Chrome/Chromium 浏览器环境
- 网络可访问大模型 API 和必要网页

### 第一次安装

在项目根目录打开 PowerShell：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\setup_all.ps1
```

脚本会安装：

- 主项目 Python 依赖
- `uv`
- MediaCrawler 依赖
- MediaCrawler 所需 Chromium
- TrendRadar 依赖

### 启动项目

```powershell
.\start.ps1
```

然后打开：

```text
http://127.0.0.1:8010/
```

如果端口被占用，先关闭旧的 `python server.py` 进程，再重新运行 `.\start.ps1`。

## API Key 设置

进入页面右上角设置面板，选择模型供应商并填写 API Key。

支持：

- DeepSeek
- OpenAI 兼容接口
- Gemini
- Anthropic
- 自定义 OpenAI-compatible 网关
- Mock 模式

Mock 模式可以演示流程，但生成质量和真实大模型不同。

## 小红书首次登录

MediaCrawler 使用浏览器登录态。

第一次抓取小红书时，可能会弹出浏览器或二维码登录页面：

1. 在页面中填写小红书帖子链接或主页链接。
2. 点击运行 Skill A。
3. 如果浏览器弹出二维码或登录页，用小红书 App 扫码登录；程序会等待最多 3 分钟，不要手动关闭浏览器。
4. 登录态会保存在本地运行目录，不要上传到 GitHub。

为了降低风险，当前策略是：

- 爆款帖子：抓标题和正文。
- 评论：默认不抓；勾选后只抓少量一级评论。
- 账号主页：默认最多尝试提取 2 篇帖子正文；不做大规模主页批量抓取，也不把纯标题当正文样本。
- 不抓二级评论。
- 不做大规模主页批量抓取。

## 上传到 GitHub

推荐使用 Git 分支上传，不直接改主分支。

```powershell
git switch -c feature/skill-a-complete-runnable
git status
git add .
git commit -m "Add complete Skill A local pipeline"
git push -u origin feature/skill-a-complete-runnable
```

推送后到 GitHub 页面创建 Pull Request。

### 必须上传

- `index.html`
- `style.css`
- `server.py`
- `skill_a_service.py`
- `requirements.txt`
- `setup_all.ps1`
- `start.ps1`
- `src/`
- `third_party/MediaCrawler/` 源码
- `third_party/TrendRadar/` 源码
- `README.md`
- `.gitignore`

### 不要上传

这些目录和文件是运行时生成物，可能很大，或者包含登录态：

```text
__pycache__/
style_extraction/
server_demo*.log
*.err.log
.env
third_party/MediaCrawler/.venv/
third_party/MediaCrawler/browser_data/
third_party/MediaCrawler/cdp_xhs_user_data_dir/
third_party/MediaCrawler/xhs_user_data_dir/
third_party/MediaCrawler/data/
third_party/MediaCrawler/**/*.pyc
third_party/TrendRadar/.venv/
third_party/TrendRadar/output/
```

当前 `.gitignore` 已经配置这些排除规则。使用 `git add .` 时它们不会被加入。

如果你不是用 Git，而是手动压缩文件夹上传，请先手动删除上述目录，尤其是 `.venv/`、`browser_data/`、`data/`、`output/`。

## 演示建议

建议演示顺序：

1. 打开设置，确认 API Key 或 Mock 模式。
2. 第一步输入目标赛道和小红书账号主页，点击“提取账号信息”。
3. 在第一步结果中展示“账号样本标题与正文”和“风格指纹摘要”。
4. 第二步输入小红书爆款帖子链接，按需勾选少量一级评论。
5. 展示帖子正文、评论、爆款骨架和相关热点。
6. 选择一个迁移方向，进入第三步。
7. 生成初稿，再用右侧微调框做一次指令修改。

## 常见问题

### 为什么账号主页有时只能提取 1 篇或标题？

小红书主页 DOM 中的隐藏链接通常不带 `xsec_token`。项目会先点击主页卡片拿到真实详情链接，再用 MediaCrawler 读取标题和正文；如果接口失败，会尝试页面可见文本兜底。如果某篇帖子不可访问、登录态失效或平台接口返回失败，会建议使用手动样本；项目不再把纯标题当正文样本。

### 为什么评论会和帖子不匹配？

旧逻辑会读取评论文件前几条，可能把同一天其他帖子的评论读进来。现在已修复为按 `note_id` 精确过滤。没有当前帖子的评论时，不会拿其他帖子评论顶替。

### 热点搜索为什么有时不是实时热榜？

TrendRadar 是先抓全量热点，再按目标赛道筛选。网页搜索会自动兜底，但搜索引擎可能超时或反爬。若外部搜索不可用，系统会显示“目标赛道备用话题”，并明确标注，不冒充实时新闻。

### 别人下载后能直接运行吗？

可以。仓库包含主项目源码和两个第三方项目源码。第一次运行 `.\setup_all.ps1` 安装依赖，再运行 `.\start.ps1` 启动。

注意：小红书抓取仍需要本机扫码登录；登录态不会也不应该上传。
