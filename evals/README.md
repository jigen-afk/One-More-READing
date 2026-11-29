# 验收运行

种子场景记录在 `seed_cases.json`。语料为自造片段，不含私人阅读记录；语义质量尚待人工核查。

使用产品真实 ASGI 入口执行确定性验收：

```powershell
python -m pytest tests -q --junitxml=evals/results/junit.xml
python evals/report.py --junit evals/results/junit.xml --output evals/results/report.json --weread-smoke evals/results/weread-smoke.json
python evals/run_benchmark.py
```

测试报告区分通过、失败、错误与跳过。无凭证环境只验证确定性产品行为，不证明真实模型质量、微信读书兼容性或真实延迟/成本。没有运行的检查不计为通过。独立评分答案与断言留在 tests/evals，不加入产品可检索资料。

`run_benchmark.py` 通过真实 `/api/runs` 执行，数据库、议题和用户事件都独立于日常使用。默认使用原有 12 题用于配对对照，只有 search 运行。显式传入 `--real-model` 才使用环境中的模型配置，并可能产生 API 费用。含生成回答的逐题结果默认保存于忽略版本控制的 `.runtime`。

扩展集包含 48 道开发题和 12 道冻结题，覆盖精确查找、上下文、归因、版本、观点修订、跨材料和无材料。两个数据集的文本、问题和题号分别维护。先用开发集诊断，选定实现后用冻结集验收；冻结题不用于修改提示和检索规则。

```powershell
python -m evals.run_benchmark --dataset evals/development_cases_v2.json --split development --modes search --output .runtime/expanded-dev-search.json
python -m evals.run_benchmark --dataset evals/frozen_cases_v1.json --split frozen --modes search --repeats 3 --output .runtime/frozen-search.json
python -m evals.run_benchmark --dataset evals/development_cases_v2.json --split development --modes rag agent --real-model --output .runtime/expanded-dev-model.json
python -m evals.run_benchmark --dataset evals/frozen_cases_v1.json --split frozen --modes rag agent --real-model --repeats 3 --output .runtime/frozen-model.json
```

每次重复都重建隔离的 SQLite 库。pass³ 按模式统计三次均通过检查的冻结题比例，使用 `--case-id` 选择单题时仅作为诊断。评分端检查目标证据是否召回、引用是否与目标材料对应、答案是否包含题目定义的关键要点、无材料时是否说明限制、以及全程是否有未经请求的笔记写入。题目的期望答案和评分规则只由运行器使用。报告记录数据集哈希、逐题结果、分组召回及延迟；自动检查保留人工语义校准与正式放行的独立状态。

挑战集另用 12 个可执行断言验证歧义定位、澄清恢复、重试、删除、所有权、外部摘要与超时。部分场景会使用两个参数执行两次。最终报告按各自分母汇总挑战集与冻结阅读题。

```powershell
$challengeTests = (Get-Content evals/challenge_cases.json -Raw | ConvertFrom-Json).cases.pytest_node
python -m pytest -q @challengeTests --junitxml .runtime/challenges-junit.xml
```

微信读书冒烟使用 `python -m evals.weread_smoke --prefer-reviews`。脚本从环境读取凭证，临时导入使用内存数据库。上方汇总命令可附加已脱敏的真实接口结果。

真实 PostgreSQL 集成需设置 `READING_TEST_POSTGRES_URL` 指向带 pgvector 的专用测试库，再运行 `python -m pytest tests/test_postgres_acceptance.py -q`。测试会创建自己的验收数据。
