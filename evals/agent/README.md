# X-Transfer Agent 评测

评测采用 Mourad Bey、黄简单、猫研所三个已有账号的写作主题。文章、账号配置、偏好和历史回复均为合成评测素材。45 篇本地资料由 15 篇答案来源和 30 篇近似干扰文档组成，每个账号的资料独立索引。边界和端到端分别创建评测专用 SQLite。网页读取和搜索使用固定资料，评测数据库和原始项目数据库相互独立。

| 数据 | 数量 | 评分 |
| --- | ---: | --- |
| 多轮主集 | 30 组、120 轮 | 显式与隐式改稿、指代、选题转写稿、复合查证写稿、长期记忆 |
| 意图组件 | 100 题，五类各 20 题 | 规则基线与模型使用同一批本轮请求；模型同时收到固定的历史前缀。另计创作检索决策与有标注的查询主体保留 |
| 原文检索 | 90 条有答案，10 条无答案 | BM25 的 Recall@5、MRR@5 与无答案仍返回数 |
| 边界 | 55 条 | 15 条缺证据工作流、5 条参考链接路由、15 条伪造引用、15 条跨账号资料、5 条失效记忆 |
| 端到端 | 70 轮 | 真实工作区与模型；自动检查完成状态、意图、回复类型（稿件或问答），以及适用的事实字符串、引用是否指向包含预期事实的原文、缺证据提示和长期记忆 |

评测默认串行。端到端可用 `--workers 2` 让两个账号同时跑，同一账号和对话内保持轮序。端到端通过表示该轮全部适用的自动检查通过。推理服务断开时保留进度，恢复后继续同一轮。若业务执行失败导致会话无法继续，该会话的受阻轮次计入失败分母。缺证据提示用字符串规则识别，另查执行记录确认是否读到了指定原文。稿件风格、语义准确性和可发布性仍需人评。Token 用量来自模型返回的事件。

## 复跑

```bash
.venv/bin/python -m evals.agent.dataset
```

本次使用 [Qwen3-4B-Instruct-2507 4-bit MLX 权重](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit)，快照 `50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b`。可以用 [MLX LM](https://github.com/ml-explore/mlx-lm) 启动本机兼容接口，或复用已有的 OpenAI 兼容评测服务。需鉴权的服务使用进程环境变量 `XTRANSFER_EVAL_API_KEY`。

```bash
mlx_lm.server --model mlx-community/Qwen3-4B-Instruct-2507-4bit \
  --host 127.0.0.1 --port 18753 --temp 0 \
  --decode-concurrency 1 --prompt-concurrency 1 \
  --prompt-cache-size 5 --prompt-cache-bytes 1610612736 --prefill-step-size 2048
```

```bash
.venv/bin/python -m evals.agent.components \
  --base-url http://127.0.0.1:18753/v1 --model default_model \
  --model-label Qwen3-4B-Instruct-2507-4bit --output evals/agent/components-results.json

.venv/bin/python -m evals.agent.pipeline \
  --base-url http://127.0.0.1:18753/v1 --model default_model \
  --model-label Qwen3-4B-Instruct-2507-4bit --output evals/agent/pipeline-results.json \
  --state-dir /tmp/xtransfer-agent-evaluation
```

两项命令都可以加 `--resume`。路由从同名的 `.progress.json` 文件读取逐题结果，边界和端到端还会复用 `--state-dir` 中的会话和运行状态。使用相同的输出路径、模型、数据和提示即可继续。

评测基线沿用改动前的正则路径。模型提示经过一次基于本套样本失败案例的调整，同集复测用于开发对照。独立留出集的泛化表现仍待验证。
