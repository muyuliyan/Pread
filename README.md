# Pread

面向 AI 研究的本地论文推荐和双语精读工具。设计见 [DESIGN.md](DESIGN.md)，手动精读流程见 [每周论文精读](docs/reading-session.md)。

## 推荐 CLI

使用 Python 3.11 或更新版本。

~~~sh
python -m pip install -e .
research collect --days 30
research rank --top 20
research weekly --no-collect
python -m unittest discover -s tests -v
~~~

采集使用 [arXiv API](https://info.arxiv.org/help/api/user-manual.html)，并按论文 ID 和版本保存元数据。可复制 pread/defaults.toml，用 research --config PATH 指定兴趣、评分权重和时区。默认使用关键词，安装 pread[semantic] 后可添加 --semantic 进行本地模型排序。推荐输出包括主推荐、最多两篇备选、分项得分和证据覆盖率。

用 Windows Task Scheduler 每周五执行 research weekly。工作目录应指向项目目录，也可以用 --db PATH 指定绝对数据库路径。每个 ISO 周保存一份结果，空候选可重试。research pause 暂停生成，research resume 恢复，research status ID read 或 skipped 可从后续候选排除论文。

单核 VPS 可运行 research collect，再用 research export-markers 导出 JSON。将文件传到本地后，用 research import-markers PATH 导入版本记录。在 Linux 上可用每周定时器运行采集。源数据收集和本地推荐可分别触发。

仓库提供 Windows 计划任务注册脚本和 Debian systemd 用户单元，也支持用快照直接生成周推荐。 [定时采集与本地推荐](docs/deployment.md)

## 双语阅读器

~~~sh
python -m pip install -e ".[reader]"
research prepare ARXIV_ID --version 1
research reader ARXIV_ID
~~~

顶部“论文”或 Ctrl+O 打开论文库，可以按标题、作者或 arXiv ID 搜索。本周推荐排在前面。打开论文后即可预读摘要，点击“准备 PDF”下载正文。英文原文模式支持按章节连续阅读，中英对照按当前段落对齐。左侧可以在章节和段落之间切换，也可以用顶部“目录”隐藏侧栏。底部显示页码与段落位置，Alt+左方向键或 Alt+右方向键可切换段落，A− 和 A+ 可调字号。

原始 PDF 以版本和 SHA-256 保存。公式、图表和扫描页可切到 PDF 查看，内置阅读器打不开时可以交给系统默认应用或打开 arXiv 页面。阅读进度和 Markdown 笔记保存在本地。

点击顶部“模型”填写 OpenAI 兼容的 API 基础地址（通常以 /v1 结尾）和服务商提供的模型 ID，再测试连接。地址和模型 ID 保存到当前论文库，界面输入的 API Key 只在本次运行中使用。也可从启动环境提供 PREAD_LLM_URL、PREAD_LLM_MODEL 和 PREAD_LLM_KEY。已有论文库设置时优先使用该地址和模型 ID，环境中的 Key 仅用于同一地址。点击“翻译当前段”或执行 research translate ARXIV_ID ANCHOR 时，当前段落发送给所配置的模型，已有译文按版本、段落内容与模型复用。

## 即时查询

~~~sh
research glossary-add "Persistent Kernel" "在多项任务完成前持续运行的内核" "本地笔记 / GPU Kernel"
research lookup "Persistent Kernel" --paper ARXIV_ID
research lookup "实验使用了哪些 GPU" --paper ARXIV_ID --semantic --explain
~~~

点击阅读器的“查询”打开悬浮窗口，默认查询当前论文，可切换为全库。精确术语优先返回本地术语表，其他查询返回 FTS5 段落与页码。安装 pread[semantic] 后可以融合向量结果。“带出处解释”只将问题与检索到的段落发送给已配置的模型。

Windows 全局快捷键默认为 Ctrl+Shift+P（显示或隐藏）、K（查询）、T（翻译）、E（解释）、N（笔记）。可在 TOML 的 [hotkeys] 下用 reader、lookup、translate、explain、note 分别设置字母、数字或 false。Esc 隐藏查询窗口，其他应用的文本可手动复制粘贴到查询框。

## 审稿、阅读反馈与论文关联

~~~sh
research review ARXIV_ID
research weekly --semantic --rerank --review --calibrate
research feedback 2026-W48 ARXIV_ID --minutes 210 --relevance 5 --understanding 4 --quality 4 --completed
research feedback-report
research related ARXIV_ID
research link SOURCE_ID TARGET_ID "比较基线" "Results, p. 6"
research research-search "FlashAttention"
~~~

默认推荐从标题和摘要提取主题相关性与公开报告线索，并结合时效性及已有外部影响数据。定量结果、评测设置、对照描述和制品链接属于报告线索。排名分把已知信号按配置权重加总，为缺失部分采用中性先验 0.5，同时列出证据覆盖率和未评维度。阅读时长由正文评审估计。

review 使用已准备的 PDF。weekly --review 会为最多五篇候选取回 PDF，并向已配置的模型发送精选摘录与相关先前论文的摘要。质量由方法、验证、比较和局限性组成。每项评分需给出可逐字核对的引用，质量总分至少需要方法和验证两项支持，创新性还需要先前工作的引用。失败的候选保留基础评分并显示原因。使用 weekly --preview 可以从本地库重新评估并查看结果，配合 --review 可试跑正文评审。周推荐存档继续用于阅读和反馈。

安装 pread[semantic] 后，可用 --rerank 加入本地二次排序。默认模型为 [BGE Reranker v2 M3](https://huggingface.co/BAAI/bge-reranker-v2-m3)，可通过 TOML 的 reranker_model 指定模型名或本地目录。

related 提供基于共享词汇的候选关联，也显示手工添加并有出处的论文关系。lookup --external 会在本地证据不足时联网查询 arXiv，返回论文元数据和链接。

## 外部证据

~~~sh
research enrich ARXIV_ID
research enrich ARXIV_ID --github-repo OWNER/REPO --openreview-id FORUM_ID --openalex-id W123
research evidence ARXIV_ID
~~~

enrich 默认按 arXiv ID 查询 Semantic Scholar 和 Hugging Face Papers。可提供已知的 GitHub、OpenReview 或 OpenAlex 标识来补充代码仓库、公开审稿或引文元数据。用 --source 限定查询来源。可用 PREAD_S2_KEY 和 PREAD_OPENALEX_KEY 配置对应服务的访问凭据。

引用量和社区投票按对数缩放后纳入低权重影响力指标，推荐卡保留来源链接。GitHub 星标和审稿结论仅作为参考信息。各来源可单独失败，已有记录仍可读取。
