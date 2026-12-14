# Ragent 三项 A/B 评测

在仓库根目录运行 `python3 scripts/benchmarks/bench.py` 查看帮助。`all` 按检索、索引写入、Agent 顺序执行，也可以只选 `retrieval`、`transaction` 或 `agent`。每次运行都会创建独立目录并打印路径。只有 `run --live` 配合环境变量 `BAILIAN_API_KEY` 才会调用百炼。

## 离线复算

只需 Python 3.10+ 标准库。`RECORDS` 指向此前百炼评测的 `bailian` 目录，或新生成的结果目录。复算直接读取原始明细，忽略已有的汇总文件。

```sh
BENCH=scripts/benchmarks/bench.py
RECORDS=/path/to/bailian
python3 "$BENCH" summarize all --records "$RECORDS"
python3 "$BENCH" summarize agent --records "$RECORDS" --out /path/to/reports
```

| 项目 | 必需明细 | 汇总及附加文件 |
| --- | --- | --- |
| 检索 | `measurements.jsonl` | `summary.json`、`differences.jsonl` |
| 写入 | `tx-measurements.jsonl` | `tx-summary.json` |
| Agent | `agent-measured.jsonl` | `agent-summary.json` |

只提供这三份 JSONL 即可复算。缺臂、重复配对、轮次不全或样本规模不符会报错。Agent 默认汇总记录中的 `fact_match`。同目录有旧 `answers-measured.jsonl` 时会校验回答摘要，另有 `cases.py` 时还会重算事实匹配。旧报告中 Q056 的人工复核使单轮 A 从自动评分 36/40 变成 37/40。脚本保留自动评分。

旧版独立对照使用另一条命令。`summarize simulation` 读取目录中已有的 `directed.csv`、`retrieval.csv`、`transactions.csv`、`ttft.csv`，剔除负轮次，单独输出 `simulation-summary.json`。前三份为本地模型下的组合检索或仅向量入库对照，最后一份为固定响应的 Agent 回放。它们与百炼实验的样本、模型、对照变量不同。

```sh
python3 "$BENCH" summarize simulation --records "$RECORDS/.."
```

## 从干净检出自检

需要 Python 3.10+、Git 完整历史、tar、JDK 17（设置 `JAVA_HOME` 或提供 `java`、`javac`）、Maven 3.9 和本机 Docker Unix socket。取数和汇总均使用标准库。脚本通过 `git archive` 导出固定提交，在临时目录构建 Spring Boot JAR，从 JAR 提取编译夹具所需的依赖。浅克隆需先补齐下列提交。

```sh
git log --no-walk --format=%H a8d70b8c 03c0d160 6a485f4a
python3 "$BENCH" check all
python3 "$BENCH" check transaction --offline-build
```

`check` 会移除子进程的百炼密钥。它使用合成数据和本机固定 HTTP 响应，实际执行检索、事务、两版 Agent 服务与 SSE 客户端。检索检查双子问和三子问的覆盖与调用次数。写入检查 1、2、5 块文档的物理事务和摘要。Agent 以一对单轮和一对追问验证工具、生成次数、历史、事实、用量和来源。自检关闭改写并省略意图树，耗时仅用于排障。`--offline-build` 只给 Maven 增加 `-o`，首次构建需准备好依赖和容器镜像。

所有项目使用 `pgvector/pgvector:pg16`。Agent 还使用 `redis:7-alpine`、`rustfs/rustfs:latest`、`apache/rocketmq:5.2.0` 的 NameServer，ARM 主机需要 Docker 能运行 `linux/amd64` 的 RocketMQ。镜像缺失时 Docker 会拉取镜像。

## 准备外部数据

将获准用于评测的 UTF-8 文件放在仓库外。以下示例使用原实验归档及售后评测包，`EVAL` 指向 `ragent-eval`。单项执行只需对应文件。

```sh
DATA=$(mktemp -d)
EVAL=/path/to/ragent-eval
cp "$RECORDS/inputs.json" "$RECORDS/corpus.jsonl" "$DATA/"
cp "$RECORDS/../docs.json" "$RECORDS/cases.py" "$DATA/"
cp "$EVAL/questions.jsonl" "$EVAL/scripts/setup.py" "$DATA/"
python3 "$BENCH" check all --data "$DATA"
```

`check --data` 先校验外部文件，再用合成样本自检。外部 Python 文件只解析指定的字面量赋值。可按以下格式提供等价的 JSON。

| 文件 | 适用项目及格式 |
| --- | --- |
| `corpus.jsonl` | 检索和写入。DragonBall 的 `results/chunks-s8.jsonl` 中的 `doc`、`index`、`content` 三字段。108 篇、337 块，文档名前缀为 FIN、MED、LAW，每篇 1 至 7 块。 |
| `inputs.json` | 检索。数组各项含 `id`、子问数组 `subs`、等长 `leaves`、来源名数组 `refs`、布尔值 `unanswerable`。叶节点取 `DB_FIN`、`DB_MED`、`DB_LAW` 或 `null`。缺少此文件时，从同目录 `dragonball-questions.jsonl`（原 DragonBall `questions.jsonl`）与 `raw-s8r.json` 的首轮 `subIntents`、`intentLeafIds` 提取复合题。 |
| `docs.json` | Agent。4 库、9 篇、15 块的数组，字段为 `id`、`doc_id`、`source`、`collection_name`、`chunk_index`、`content`、`embedding_text`。 |
| `questions.jsonl` | Agent。售后题库，字段为 `id`（如 `Q001`）、`question`、`answer`、`ref`（来源名数组）。题号顺序固定在 `cases.py` 的 `SINGLE` 和 `FOLLOWUPS`。 |
| `cases.json` 或旧 `cases.py` | Agent。`facts` 为题号到正则表达式的映射，`followups` 是按顺序排列的 `[首轮背景, 追问正文, 关联题号]` 数组，关联题号为 1、5、10、12、28、36、44、56。 |
| `intents.json` 或旧 `setup.py` | Agent。10 个意图组成的数组，每项为 `[代码, 名称, 层级, 父代码, 集合, 描述, 示例列表]`，对应原 `INTENTS`。 |

## 百炼复测（会消耗额度）

在终端安全注入 `BAILIAN_API_KEY`。脚本使用 `dashscope.aliyuncs.com` 上的 `qwen3.7-text-embedding-flash`（1024 维）、`qwen3.7-text-rerank`、`qwen3.7-flash-2026-07-15`（改写与意图）、`qwen4-35b-a3b`（主 Agent），模型名固定在 `runtime.py`。应用配置仅传递给临时进程。示例命令按需选一条。

```sh
python3 "$BENCH" run all --live --data "$DATA"
python3 "$BENCH" run retrieval --live --data "$DATA"
python3 "$BENCH" run transaction --live --data "$DATA"
python3 "$BENCH" run agent --live --data "$DATA"
```

建库、预检、预热、恢复旧索引和追问历史准备也有模型调用，统计只计正式样本。原实验检索复用了已建好的百炼向量，本脚本从文档块重新生成；每次运行两臂共享同一份检索快照。云端模型、缓存、网络和向量浮点值均可能影响复测。逐字节核对历史数字请使用 `summarize`。

## 统计口径

外层并发 1，同一输入轮换 AB 和 BA。时间单位为毫秒，P50、P95 取升序第 `ceil(p × n)` 项，降幅为 `100 × (A-B)/A`。负值表示增加。预检与预热单独记录。超时、失败与降级计数可在汇总中查到。

1. **复合题检索**。在 `a8d70b8c8c33` 上构造 A 组 `Runnable::run`，B 组用默认 `ragContextExecutor`。共享通道、向量复用、跨库查询、精排与预算。`System.nanoTime()` 包围一次 `RetrievalEngine.retrieve` 调用，排除改写、意图解析和生成。预检 8 对，每个子问分组各预热 20 对。269 道双子问题和 29 道三子问以上题，各测 5 轮。统计整题延迟、可回答题的全部来源覆盖、分片集合与顺序差异。仅在双方每个子问均返回 10 条时比较首位分片。
2. **索引写入**。同版 `ChunkIndexWriter` 原子替换关系块和向量。每次先恢复同样的旧索引。A 在显式事务内插入计时标记后计算 Embedding，B 在事务前计算。使用 `pg_xact_commit_timestamp(xmin) - transaction_timestamp()`，核对标记、旧块软删、新块、向量的 `xmin` 与行数。`heldMs` 是数据库事务时长，`totalMs` 从已分块输入计至客户端收到提交结果。按 1、2 至 4、5 至 7 块分档，各预热 5 对，108 篇各测两轮。`content_mismatches` 比较内容和元数据，`mismatches` 还包含向量。
3. **Agent 首字**。A `03c0d160` 先在工具内生成，B `6a485f4a` 返回证据。启动两版真实服务，统一主提示词并检查公共提示词及向量摘要。预检 3 对、预热 2 对。40 道单轮和 8 个追问各测一次。追问先由一臂写入首轮，再复制会话、消息和状态到另一库，核对状态摘要。客户端从发请求计到最后一次检索完成后首个非空 `message` 的 `type=answer` 正文。`visible_ms` 单列最早可见文本，`opening` 标记工具前开场白。按单轮、追问及两臂都命中的子集汇总调用数、Token、总耗时、来源与目标事实。Token 按回执完整的请求统计，`missing_usage` 记录缺失。事实匹配仅检查预设目标，无法覆盖整篇回答质量。

## 结果和清理

默认写入 `scripts/benchmarks/results/` 下的新目录，可用 `--out` 指定父目录。`run.json` 记录运行类型，`bailian` 为真实请求，`simulation` 为合成自检，`historical-simulation` 为旧 CSV，缺少清单的历史明细标记为 `external-records`。新运行保留摘要、指标明细、构建和启动日志，Agent 回答只记录哈希及评分。日志和外部夹具留在本机。

每次创建独立容器，端口只绑定本机回环地址。PostgreSQL 数据放在临时内存卷，启用提交时间跟踪。正常结束、报错、Ctrl+C 或 SIGTERM 会关闭服务、删除本次容器和构建目录。强制终止后，可从本次 `run.json` 取 `container_label`，用 `docker ps -a --filter "label=$LABEL"` 核对残留，再对相应容器 ID 执行 `docker rm -fv ID`。重新运行会创建新目录，原记录可继续离线复算。
