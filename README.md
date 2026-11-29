# 回读 · Reading Agent

本地运行的个人阅读回顾工具。导入 EPUB/TXT 和旧划线，按问题找材料，打开对应原文，在议题里保存新的想法。

从项目根目录执行以下命令（Windows 用 `npm.cmd` 也可以）。

```powershell
python -m pip install -r requirements.txt
npm --prefix apps/web ci
npm --prefix apps/web run build
python -m alembic upgrade head
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

打开 [本地应用](http://127.0.0.1:8000)。开发前端时可另开终端运行 `npm --prefix apps/web run dev`。默认数据库是 `data/reading.db`。应用以单人、本机使用为目标，请绑定环回地址。

1. 进入「书库」，导入 EPUB 或 TXT。在书籍页展开「导入已有笔记」，粘贴划线或导入 JSON；JSON 格式示例在表单内。
2. 在「回顾」提问，点击材料打开原文侧栏。只有确认到正文位置的划线会标出相应选区。
3. 在议题或侧栏保存想法。「笔记」可搜索、编辑、排除 AI 使用或移到回收站；「设置」可导出和恢复。

### 可选配置

将 `.env.example` 复制为本地 `.env` 后只填写需要的项目，并重启服务。

- `WEREAD_API_KEY` 启用「设置 → 微信读书同步」。同步遍历全部笔记本，导入划线与个人想法并保留来源 ID 和位置字段。未确认版本的划线以未定位状态保存。同步按书写入，失败后可重新执行。
- `MODEL_API_KEY`、`MODEL_BASE_URL`、`MODEL_NAME` 一起启用固定 RAG 与动态补查。模型供应商会收到当前问题、相关议题记录和召回的资料。当没有模型配置时仍能找材料、查看来源、保存和继续议题。
- 回顾页面使用一个输入框。直接发问即可回顾，跨书比较会自动补查证据；输入「联网搜索：卡尔维诺」可查公开资料。搜索服务只收到本轮明确指定的公开关键词或书名。搜索摘要和链接在「公开资料」中单独展示。
- 公开书目默认使用 [Open Library](https://openlibrary.org/dev/docs/api/search)，无需密钥。设置 `BRAVE_SEARCH_API_KEY` 后改用 [Brave 网页搜索](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started)。`PUBLIC_WEB_SEARCH=0` 关闭这一路。配置微信读书并设 `EXTERNAL_SEARCH=1` 可额外返回该来源的公开书目和热门划线片段。
- 可选配置 `TYPESAFE_API_KEY` 和 `JEV_MODEL` 以使用 [TypeSafe Jev](https://docs.typesafe.ai/introduction/quickstart) 判断尚不明确的回顾意图。启用后，分类服务会收到这次提问的一部分，用于选择回顾方式。置信度不足或服务不可用时使用本地规则。联网条件和写入授权由应用代码决定。
- 本地向量检索使用 `requirements-embedding.txt`、已下载的 Sentence Transformers 模型目录 `EMBEDDING_MODEL_PATH` 及对应 `EMBEDDING_VERSION`。索引在后台补建，默认启用无密钥的关键词检索。
- PostgreSQL 路径使用 `docker compose up -d db`，然后将 `DATABASE_URL` 设置为 `postgresql+psycopg://reading:reading_local_dev@127.0.0.1:5432/reading`，再运行迁移。该用户名和密码用于 Compose 创建的本地数据库。

### 验收与维护

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
python -m evals.run_benchmark
python -m playwright install chromium
python -m tests.browser_smoke
```

浏览器验收使用独立数据库和合成资料。已安装 Edge 或 Chrome 时，也可通过 `PLAYWRIGHT_BROWSER_EXECUTABLE` 指定可执行文件。

微信读书的只读采样使用已配置的凭证，运行 `python -m evals.weread_smoke --prefer-reviews --verify-overview`，只输出字段名与计数。全量验收可运行 `python -m evals.weread_full_sync --confirm-read-all`。命令以单 worker 限速读取，使用临时 SQLite 并只输出汇总。

备份 SQLite 使用 `python -m backend.app.backup data/reading.db data/backup.db`。恢复时保留最新数据库用于提供永久删除标记，执行 `python -m backend.app.backup data/backup.db data/restored.db --privacy-db data/reading.db`。恢复会写入新文件并取消旧快照中未完成的回顾。检查恢复文件后，停止应用，将 `DATABASE_URL` 指向新文件，再重启。原 EPUB/TXT 字节和解析正文均在同一数据库中。

SQLite 用于开箱运行。真实 PostgreSQL/pgvector、中文向量检索和冻结集自动评测已验收。独立人工语义校准与真实阅读反馈是后续发布条件。参见 [最新修复验收](evals/results/repair-acceptance-2026-11-16.md)、[评测命令](evals/README.md)和[实现取舍](docs/adr/0001-local-review.md)。
