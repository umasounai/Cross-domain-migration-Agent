# Content Crawling

功能：提取平台内容正文、评论和账号样本。

- `media_crawler/`: 精简后的 MediaCrawler 运行源码，保留小红书和知乎链路。
- 后端默认通过 `backend.settings.MEDIACRAWLER_DIR` 指向这里。
- 运行产物如 `browser_data/`、`data/`、缓存和虚拟环境不应提交。
