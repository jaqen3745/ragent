# 入库服务

`ragent_ingest` 把一份文件变成带向量的分块。只给 Java 调用，放在内网，不碰数据库和文件存储。

| | Java | Python |
|---|---|---|
| 文件 | 上传、存储、识别类型 | 解析 |
| 图片 | 存进资产桶，分块成功后删掉这篇文档不再用的 | 识别内容、起文件名（`文档 ID/内容摘要`）、写进分块里的链接 |
| 分块 | 分配 ID、写库、改状态，全在一个事务里 | 切分、向量化 |
| 失败 | 按任务表重试 | 说清楚是文件的问题还是服务的问题 |

代码和对话服务在一个项目里，单独起一个进程：解析大文件很吃 CPU 和内存，不能拖慢对话。

## 接口

地址是 `rag.ingestion.service-url`，请求头 `Authorization: Bearer <rag.ingestion.service-token>`。

| 接口 | 请求 | 返回 |
|---|---|---|
| `POST /ingest/v1/documents` | 表单：`request` 是 JSON，`file` 是文件内容 | 逐行 JSON，见下 |
| `POST /ingest/v1/embeddings` | `{vector, texts}` | `{vectors}`，顺序和 `texts` 一致 |
| `POST /ingest/v1/pipelines/validate` | 数据通道的加工配置 | 不合法时说明原因，Java 保存前调用 |
| `GET /healthz` | | |

`request` 的字段见 `spec.py`：文档 ID、文件名、类型、图片地址前缀、解析档位、分块参数、向量模型和维度，选了数据通道的再加 `processing`。分块参数的默认值在 Java 那边。

`documents` 每行一个对象，按 `type` 区分：

| type | 内容 |
|---|---|
| `step` | 做完一步：`name`、`status`（`success`、`failed`、`skipped`）、`durationMs`、`message`，分块加工还有第一块的结果 `sample` |
| `asset` | 一张图片：`key`、`mime`、`data`（base64） |
| `chunk` | 一个分块：`index`、`content`、`embeddingText`、`metadata`、`vector` |
| `done` | 全部成功，`parser` 是用的解析器 |
| `error` | 失败，`code` 和普通响应一样，`A` 开头是文件的问题，不用重试 |
| `ping` | 每 15 秒一次，表示还在处理 |

- 没收到 `done` 就不算成功，前面收到的都不能写库。分块是边算向量边发的，所以会在 `embed` 完成之前就开始到。
- 向量是 float32 小端字节的 base64。
- Java 断开后，Python 立刻停下来。

## 解析

| 格式 | 怎么解析 |
|---|---|
| Markdown、TXT | 标题、段落、列表、表格、代码、图片 |
| CSV、Excel | 一张表一个表格，首行是表头 |
| 网页、XML、RTF、JSON、源代码 | 只取文字 |
| 图片、SVG | 视觉模型写成一段文字 |
| PDF、Word、PPT，选了“复杂表格”的 Excel | MinerU 云端解析，要配 `MINERU_API_KEY` |

新增格式：在 `parsers/` 写一个“字节 → 块”的函数，登记到 `registry.py`，再把类型加进 Java 支持的清单。

## 数据通道

在直接分块的基础上，分块前后各多一步模型加工。步骤和顺序固定，配置由 Java 存，规则在 `spec.py`：

| 步骤 | `name` | 可以做什么 |
|---|---|---|
| 解析 | `parse` | 限制文件类型 |
| 全文加工 | `enhance` | 整理全文、关键词、元数据 |
| 分块 | `chunk` | 和直接分块一样 |
| 分块加工 | `enrich` | 关键词、摘要、问题、元数据 |
| 向量化 | `embed` | |

- 关键词、摘要、问题加进用来算向量的文本，正文不变；全文关键词加给每个分块。元数据只存不用。
- 整理全文会替换正文。每次给模型 4000 字左右，表格、图片、代码不给。出错、被截断、少了四成以上的段落用原文；超过 20 万字不整理。
- 两步加工都可以带条件，几条全部满足才执行。
- 单次加工失败就跳过并计数，全部失败这一步才算失败。
- 加一种加工项：在 `prompts.py` 写提示词，在 `enrich.py` 登记怎么读结果，在 `spec.py` 放行，前端在 `src/lib/ingestionPipeline.ts` 加选项。

## 和原来 Java 版的差异

`tests/fixtures/ingest/java/` 是 Java 版录下的结果，`tests/ingest/test_parity.py` 逐条对比。除了下面这些，分块逐字一致：

- GBK 的 TXT、Markdown 能正常读，原来是乱码；带 BOM 的 Markdown 第一行标题能认出来。
- 紧跟在段落后面的 Markdown 表格能认出来。
- Excel 里 12 位以上的整数完整显示，原来是 `1.23457E+11`；中文日期里没有多余的反斜杠。
- Excel 公式读存好的结果，不重新计算。没存结果的格子是空的，步骤说明里会提醒。
- 网页按标签分段更细；RTF 保留列表符号和表格分隔符。
- 表情符号按 1 个字算，原来算 2 个。
- 文件损坏直接报错，不再重试 3 次。
- MinerU 任务多时排队等，原来等 30 秒就失败。并发数 `mineru.concurrency-limit` 是每个进程的。

## 上限

Excel 200 万个单元格，压缩包解开后 1GB，SVG 宽 1600、高 8000 像素。每个进程同时在本机解析 4 份，MinerU 的不算在内。

实测（测试机）：

- 50MB 的文本、CSV、网页，解析加分块不到 25 秒；150 万格的 Excel 约 20 秒、占 1.1GB 内存。
- 慢在写库：每条向量要更新索引，10 毫秒左右。50MB 纯文本有两万多块，单份要 3～6 分钟；普通文档几十块，感觉不到。
- 四份 50MB 的文件一起处理，Java 限 1GB 堆能完成，再多就可能内存不够。这时调小 `rag.knowledge.task.concurrency`。
