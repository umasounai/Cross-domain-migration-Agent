# Media Crawler Runtime

This is a reduced MediaCrawler runtime used by the local backend.

Kept platform paths:

- Xiaohongshu: note detail, first-level comments, and profile sample extraction.
- Zhihu: source code and configuration retained for the platform entry and future integration.

Removed from the upstream project: unused platform implementations, bundled WebUI/API, docs, unrelated language READMEs, Node package metadata, and dev-only files.

Runtime folders such as `browser_data/`, `data/`, `.venv/`, and cache directories are local-only and ignored by Git.
