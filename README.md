# S3-MATCH-027 · 推荐理由与证据字段一致性校验器

会员空间平台 · Stage iii 供需、匹配与商机模块。实现匹配批次写库前的推荐理由
校验：证据与实体快照不一致的理由删除；删光有效理由的候选整条丢弃并记入
`match_run` 丢弃日志。

## 校验规则（本单核心）

`validate_reasons(match, snapshot)` 对每条理由的每个 evidence 依次核对四条规则，
任一不满足即删除该条理由并记录失败原因（短路取首个失败，一因一记录）：

| # | 规则 | 失败码 |
|---|------|--------|
| 1 | `field_path` 在快照中存在 | `field_path_missing` |
| 2 | `value` 与快照值相等 | `value_mismatch` |
| 3 | `updated_at` 非空 | `updated_at_empty` |
| 4 | 理由文本包含该 value 的展示值 | `text_missing_display_value` |

一个候选被删得没有任何有效理由时：整条推荐丢弃，**不写入 match 表**
（复核队列以 match 表为数据源，不写入即不进队列），并向 `match_run.discard_log`
追加一条记录（候选 + 原因 + 失败明细 + 时间戳）。

### 规则语义的精确定义

- **field_path**：点分路径，支持 dict 键与列表下标（`company.revenue_cents`、
  `company.tags.0`）。路径中途不可下钻（对字符串再取子路径）按「不存在」处理。
- **相等**（规则 2）：类型敏感。布尔与整数互不相等（`True != 1`，布尔/数字混同
  是典型数据事故）；整数与浮点按数值相等（`100 == 100.0`，JSONB 数字类型不稳定）；
  `None` 只与 `None` 相等。
- **非空**（规则 3）：`None` 与纯空白字符串都算空。
- **展示值**（规则 4）：
  - 字符串 → 原样；
  - 布尔 → 小写 `true`/`false`；
  - 整数 → 不带千分位分隔符的十进制（金额按「分」存整数，展示值即分数值；
    需要「元」展示时由上游在 `evidence.value` 里给出元值）；
  - 浮点 → 去尾零十进制（`2.0 → 2`）；
  - `None` → 空串，无法满足「文本包含」，按规则 4 判失败。
- 没有任何证据的理由无法核对，按 `field_path_missing` 删除。

## 代码结构

| 文件 | 职责 |
|------|------|
| `app/validator.py` | `validate_reasons` 纯函数：路径解析、相等判断、展示值、逐证据核对 |
| `app/batch_pipeline.py` | `process_match_batch`：批次写库前管道（校验→写 match→写 discard_log） |
| `app/models.py` | `match_run`（含 `discard_log` JSONB 字段）、`match` 模型 |
| `alembic/versions/0001_match_tables.py` | 基础表迁移（独立验收环境用） |
| `alembic/versions/0002_match_run_discard_log.py` | **match_run 丢弃日志字段迁移**（本单交付物） |
| `tests/` | AC1/AC2/AC3 逐条对应测试 + 边界用例 + 迁移测试 + PG 集成测试 |

## 运行与测试

```bash
pip install sqlalchemy==2.1.9 alembic==1.20.1 pytest==9.2.0
python -m pytest        # 默认 38 项，无需数据库
```

PostgreSQL 集成测试（平台约定 PG16，本机验证用 PG17）：

```bash
export TEST_PG_URL=postgresql+psycopg2://postgres:***@127.0.0.1:5433/postgres
python -m pytest -m "" tests/test_postgres_integration.py
```

迁移（连接串只从环境变量 `DATABASE_URL` 读取）：

```bash
DATABASE_URL=postgresql+psycopg2://... alembic upgrade head
```

## 与其他工单的对接点

- `match_run` / `match` 基础表由平台基础工单统一建表；已有该两表时删除
  0001、只执行 **0002（discard_log 字段迁移）** 即可接入。
- 上游匹配算法产出候选（`app.validator.Match` + 每候选的快照 dict），
  在批次写库前调用 `process_match_batch(session, run, candidates, snapshots)`；
  事务由调用方管理（本函数只 flush），可嵌入更大的写库事务。
- 复核队列工单：队列数据源是 `match` 表，丢弃候选天然不进队列；
  若需要「丢弃透明化」UI，读 `match_run.discard_log`。
- `org_id`/`site_id`/`created_by` 以 UUID 字符串建模；平台基础约定若为
  BIGINT，只改模型列类型，业务代码零改动。

## 数据与保密

测试数据全部虚构（公司名「蓝鲸制造」等为虚构名称），不含任何真实个人/企业信息；
交付物不含客户名称。配置与密钥只从环境变量读取，代码零硬编码连接串。

## 测试清单与 AC 对应

- AC1（不一致理由移除）→ `tests/test_ac1_inconsistent_reason_removed.py`（7 项）
- AC2（无有效理由候选丢弃、不写 match 表）→ `tests/test_ac2_candidate_discarded_not_in_match_table.py`（4 项）
- AC3（丢弃日志记录候选与原因）→ `tests/test_ac3_discard_log_records_candidate_and_reason.py`（4 项）
- 边界（嵌套/列表路径、布尔/浮点/None、千分位、空快照、顺序保持、超长文本）→ `tests/test_edge_cases.py`（21 项）
- 迁移链可执行 + 模型/迁移列一致 → `tests/test_migrations.py`（2 项）
