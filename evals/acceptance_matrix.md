# 首轮验收范围

确定性测试见 [JUnit](results/junit.xml) 和 [汇总](results/report.json)。检索结果见 [开发基准](results/benchmark.json)。

| 能力 | 自动化入口 | 检查内容 |
| --- | --- | --- |
| TXT / EPUB | `tests/test_api_acceptance.py` | 真实上传、解析、正文查询 |
| 导入幂等与修订 | 同上 | 文件去重、来源笔记去重、本地修订保留 |
| 保存与持久化 | 同上 | operation_id 重试、重建应用后仍存在、提交后回执前超时注入 |
| 删除与排除 | 同上 | 回收恢复、永久删除、导入不复活、排除后不进入回顾 |
| 运行与 SSE | 同上 | 真实运行入口、终止状态、SSE 快照 |
| 无凭证 | 同上 | 微信读书拒绝未配置调用；模型路径明确说明限制 |
| 原文定位 | `tests/test_ingestion_acceptance.py` | 重复句、错版本、规范化、跨段、Unicode、章节筛选 |
| 运行状态 | `tests/test_run_store_acceptance.py` | 重复事件、并发占用、旧版本恢复、取消与所有权 |
| 评分报告 | `tests/test_evaluation_report.py` | 失败阻断、跳过不等于通过、空运行不算成功 |
| 受控模型行为 | `tests/test_agent_acceptance.py` | 写入权限、引用核验、无回执假保存、澄清恢复 |
| 检索基准 | `evals/run_benchmark.py` | 真实运行入口、逐题及分组召回、无答案、trace 与延迟 |
| 浏览器端到端 | `python -m tests.browser_smoke` | 真实 Edge，上传 TXT、导入划线、创建议题、打开原文、保存想法、重启后笔记只出现一次、移动宽度 |
| 备份与恢复 | `tests/test_backup_acceptance.py` | 保留笔记，旧快照应用最新永久删除标记 |
| 微信读书抽样 | `python -m evals.weread_smoke --prefer-reviews` | 官方 1.0.5 网关、笔记本分页、划线和想法内容、内存导入去重 |
| PostgreSQL | `READING_TEST_POSTGRES_URL` 配合 `tests/test_postgres_acceptance.py` | 真实实例上的并发回执、pgvector 插入、所有权过滤与排除 |

尚需单独取得的发布证据：

- 真实 PostgreSQL / pgvector 集成与恢复演练。本轮运行了 SQLite 迁移及备份恢复，校验了 PostgreSQL 迁移 SQL。
- 真实模型 C/D 与固定 RAG B 的质量、成本、延迟配对评测。
- 全量微信读书同步和外部正文定位。真实网关检查只采样了少量资料。
- 冻结验收集三次独立运行、人工校准语义评分与真实阅读反馈。

自动化只证明执行过的样本行为，不证明线上风险为零。不将未执行项目混入成功率。
