# Cross-domain Migration Agent

这是一个面向内容创作者的跨领域迁移 Agent。系统会把外部爆款内容拆成可复用的传播骨架，再结合目标账号风格、目标赛道和实时热点，生成新的原创内容方向与文案草稿。

本仓库是课程演示用的完整可运行版本，已经把 Skill A 需要的本地后端、MediaCrawler 小红书/知乎抓取能力、TrendRadar 热点库能力和前端流程整合到同一个项目中。

## 功能流程

项目当前按三步组织：

1. 账号信息提取
   - 支持手动粘贴账号代表作。
   - 支持小红书账号主页少量提取风格样本。
   - 支持公众号名称/文章链接提取。
   - 支持知乎主页、回答或文章链接提取。
   - 输出账号定位、受众痛点、表达语气、结构习惯和风格指纹。

2. 热点搜索与爆款帖子提取
   - 支持小红书爆款帖子链接提取标题、正文和少量一级评论。
   - 支持手动粘贴爆款文本兜底。
   - 使用 TrendRadar 本地热榜库作为热点候选。
   - 使用网页新闻搜索作为目标赛道相关热点补充。
   - 只展示与目标赛道、账号样本、爆款内容更相关的热点，并把热点信息写入后续拆解和生成上下文。

3. 成果展示与用户指令微调
   - 输出爆款结构分析、传播骨架、可迁移公式和跨领域方向。
   - 用户选择方向后生成初稿。
   - 支持继续输入微调指令，让模型基于当前结果修改文案。

## 目录结构

```text
.
├─ index.html                         前端页面
├─ style.css                          前端样式
├─ app.js                             前端入口
├─ server.py                          本地服务入口
├─ backend/                           本地 API 与 Skill A 后端
│  ├─ app.py
│  ├─ settings.py
│  └─ services/
├─ src/                               前端业务模块
│  ├─ core/
│  ├─ data/
│  ├─ ui/
│  └─ workflow/
├─ content_crawling/media_crawler/    精简内置 MediaCrawler 源码
├─ trend_tracking/trend_radar/        精简内置 TrendRadar 源码
├─ setup_all.ps1                      Windows 一键安装依赖
└─ start.ps1                          Windows 一键启动
```

## 环境要求

- Windows 10/11
- Python 3.10 或更高版本
- PowerShell
- Chrome/Chromium 浏览器环境
- 可访问大模型 API 的网络环境

首次安装会自动安装 `uv`，并为内置的 MediaCrawler 和 TrendRadar 创建各自的运行环境。

## 快速启动

在 PowerShell 中进入项目根目录：

```powershell
cd "你的项目目录"
```

首次运行先安装依赖：

```powershell
.\setup_all.ps1
```

启动本地服务：

```powershell
.\start.ps1
```

打开浏览器访问：

```text
http://localhost:8010
```

如果 PowerShell 不允许执行脚本，先在当前窗口临时放开权限：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\setup_all.ps1
.\start.ps1
```

## API Key 设置

项目不会在仓库中保存任何 API Key。启动页面后，在设置面板里填写自己的模型服务配置：

- Provider
- API Key
- Base URL
- Model Name

配置会保存在浏览器本地，不会提交到 GitHub。

## 小红书首次使用说明

小红书抓取依赖浏览器登录态。首次运行小红书账号或帖子提取时，系统可能会打开浏览器窗口：

1. 如果出现登录页，请用小红书 App 扫码登录。
2. 登录后保持浏览器窗口不要立刻关闭。
3. 后端会等待登录态稳定，再继续抓取。
4. 登录态只保存在本机运行目录中，不要上传到 GitHub。

为了降低风控风险，项目默认只做少量提取：

- 爆款帖子：提取标题、正文，可选少量一级评论。
- 账号主页：只提取少量可访问帖子作为风格样本。
- 不做大规模主页批量抓取。
- 不抓二级评论。

如果某条小红书链接无法提取，常见原因是：

- 链接需要登录后才能访问。
- xsec_token 已过期。
- 笔记被删除、限流或需要 App 内打开。
- 当前账号触发验证。

建议换一条新复制的网页端链接，或先手动粘贴爆款文本继续演示。

## 热点模块说明

热点来源有两类：

1. TrendRadar 本地热榜库
   - 适合提供当天综合热榜候选。
   - 本身不是按目标赛道定向搜索，所以后端会再做相关性筛选。
   - 首次没有本地热点数据库时，第二步账号热点推荐会自动预热一次；之后会直接读取已有数据库。

2. 网页新闻搜索
   - 根据目标赛道、账号定位和爆款内容生成查询词。
   - 搜索结果会与 TrendRadar 候选合并排序。
   - 最终只把相关度更高的热点展示并传给后续生成流程。

如果网络不稳定，网页搜索可能超时；系统会自动退回 TrendRadar 和手动输入热点。

## 常见问题

### 端口打不开

确认服务已经启动，并访问：

```text
http://127.0.0.1:8010
```

如果端口被占用，先关闭旧的 Python 服务后重新运行：

```powershell
.\start.ps1
```

### MediaCrawler 提示缺少模块

请重新运行：

```powershell
.\setup_all.ps1
```

本仓库已经包含 MediaCrawler 运行需要的 `cache/` 源码目录。不要删除：

```text
content_crawling/media_crawler/cache
```

### 小红书打开后很久才返回

这是登录、验证码、页面加载和平台限流共同造成的。演示时建议：

- 提前运行一次，完成扫码登录。
- 使用刚复制的、能在浏览器打开的帖子链接。
- 账号主页提取作为可选项；如果不稳定，可以手动粘贴 1-3 篇账号代表作。
- TrendRadar 热点更新可以每天提前运行一次，演示时不一定每次都更新。

## 上传注意事项

可以上传的内容：

- 前端源码：`index.html`、`style.css`、`app.js`、`src/`
- 后端源码：`server.py`、`backend/`
- 内置工具源码：`content_crawling/media_crawler/`、`trend_tracking/trend_radar/`
- 安装和启动脚本：`setup_all.ps1`、`start.ps1`
- 说明文档：`README.md`、`UPLOAD_GUIDE.md`

不要上传的内容：

- `.venv/`
- `browser_data/`
- `data/`
- `output/`
- `__pycache__/`
- 本地日志
- API Key、Cookie、登录态文件

`.gitignore` 已经默认排除了这些运行时文件。

## 课程分工对应

- 王喆平：小红书账号风格提取、小红书爆款帖子提取、Skill A 后端整合。
- 王潇瑶：前端展示、公众号账户提取。
- 刘语涵：调研报告与内容大纲。

本版本重点保证 Skill A 能作为一个可运行模块接入主项目，并能在本地演示账号风格、爆款结构、热点筛选和跨领域迁移生成的完整链路。
