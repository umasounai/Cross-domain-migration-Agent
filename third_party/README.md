# Third-party tools bundled for Skill A

This directory contains the minimum source trees needed by the local Skill A pipeline.

- `MediaCrawler/`: used to fetch Xiaohongshu note detail text, optional first-level comments, and a small number of creator profile samples.
- `TrendRadar/`: used to build/read a local hot-topic database. Skill A then reranks candidate hot topics against the current target domain, source note, and creator samples.

Large or sensitive runtime artifacts are intentionally not included:

- browser login state
- crawler output data
- virtual environments
- cache folders
- debug screenshots

On first run, these projects may create runtime folders such as `browser_data/`, `data/`, `cache/`, and `output/`.
