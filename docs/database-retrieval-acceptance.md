# 数据库和混合检索验收

本轮使用独立 PostgreSQL 16.15 和 pgvector 0.8.6 实例执行 Alembic 升级及集成测试。Windows 验收实例使用 [conda-forge 的 PostgreSQL 与 pgvector 发行包](https://anaconda.org/conda-forge/pgvector)，仅绑定本机环回地址。数据库在正常停机后重启，Alembic 版本仍为 `0002`，同一写入操作重放返回原笔记 ID，库中只有一条对应记录。SQLite 和 PostgreSQL 验收均使用临时库、自造笔记，无 `.env` 配置变更。

PostgreSQL 在数据库内执行余弦排序，应用取有限候选后与关键词结果做 RRF 融合。检索约束包含所有者、可见状态、模型版本、原文版本和向量维度。SQLite 使用相同候选规则与 Python 精确余弦排序。编码器故障时保留关键词搜索。

混合检索用例验证了纯关键词和纯向量候选都能进入结果，双路命中优先，并能排除不同维度的向量。数据库用例验证了同一 operation ID 的并发写入只保存一次、软删除后重新恢复并重建向量、所有者隔离和排除。证据恢复用例只提交标识、版本与哈希，确认排除后旧引用失效。

关键词开发集复测中，42/42 道有资料题找齐标注资料，6/6 道无资料题未返回候选。较长问题要求至少两个关键词切片匹配，明确写为《书名》的标题和直接原句匹配仍参与检索。此结果仅来自开发集。

真实中文向量冒烟用 [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)，固定 revision `7999e1d3359715c523056ef9478215996d62a620`，离线加载 safetensors。用「潮汐」搜索三条自造笔记，关键词检索无结果，启用真实 512 维向量后，SQLite 和实际 pgvector 实例都将包含「月球引力使海水呈周期性上涨和下落」的材料列在首位，且引用能回到原句。此处验证实际模型到检索的链路。

在另外准备的 pgvector 空库中复测数据库路径：

```powershell
$env:READING_TEST_POSTGRES_URL = 'postgresql+psycopg://<user>@127.0.0.1:<port>/<isolated_database>'
$env:DATABASE_URL = $env:READING_TEST_POSTGRES_URL
python -m alembic upgrade head
python -m pytest -q tests/test_postgres_acceptance.py tests/test_hybrid_retrieval_acceptance.py
```

在不配置 PostgreSQL 的环境，运行 `python -m pytest -q tests/test_hybrid_retrieval_acceptance.py` 可复核 SQLite 路径。使用真实模型需要安装 `requirements-embedding.txt` 并将本地模型目录和版本设置为 `EMBEDDING_MODEL_PATH` 与 `EMBEDDING_VERSION`。
