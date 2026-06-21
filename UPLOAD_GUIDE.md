# GitHub upload guide

This folder is prepared as a complete runnable project.

## 1. Create a GitHub repository

Create an empty repository on GitHub. Do not initialize it with README, `.gitignore`, or license because this project already contains those files.

## 2. Initialize local git

Run these commands in this project root:

```powershell
cd "C:\Users\wangzhe\Desktop\钉子\跨领域迁移\Cross-domain-migration-Agent-account_crawler\Cross-domain-migration-Agent-account_crawler"
git init
git branch -M main
git config user.name "你的名字"
git config user.email "你的邮箱"
git add .
git status
git commit -m "Add complete Skill A runnable project"
```

## 3. Push to GitHub

Replace the URL with your repository URL:

```powershell
git remote add origin https://github.com/你的用户名/你的仓库名.git
git push -u origin main
```

## 4. What should be included

The repository should include:

- main web app files
- `backend/`
- `content_crawling/media_crawler`
- `trend_tracking/trend_radar`
- `setup_all.ps1`
- `start.ps1`
- `requirements.txt`

## 5. What should not be included

The `.gitignore` excludes generated or sensitive runtime files:

- crawler login state
- crawler output data
- TrendRadar output database
- virtual environments
- cache folders
- server logs
- Python cache files
- API keys

Before pushing, `git status` should not show files like:

- `content_crawling/media_crawler/browser_data/...`
- `content_crawling/media_crawler/data/...`
- `trend_tracking/trend_radar/output/...`
- `.venv/...`
- `server_skill_a.log`
