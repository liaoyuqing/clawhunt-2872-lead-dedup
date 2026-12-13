# S2-CRM-037 线索撞单识别与重复线索合并

会员空间平台 CRM 模块：线索判重、候选查询与重复线索合并。判重规则集中在 `crm/dedup/lead.py`，合并规则在 `app/services/lead_merge.py`。

## 技术栈

- Python 3.11、FastAPI 0.115、SQLAlchemy 2.0、Alembic 1.14、Pydantic 2.10
- PostgreSQL 16 + `pg_trgm`（生产与集成测试）；SQLite 仅用于本地快速单元测试
- 业务表统一字段：`id`(UUID)、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）
- 配置与密钥只从环境变量读取；无任何向境外发送数据的第三方 SDK

## 目录结构

```
app/
  api/leads.py            # 创建/入库、候选、合并、详情接口
  core/config.py          # 环境变量配置
  core/clock.py           # UTC 时钟（测试可冻结）
  core/db.py              # 引擎与会话
  iam/stub.py             # S2-IAM 权限桩（X-User-Id / X-Org-Id / X-Perms）
  models/crm.py           # Company / Contact / Lead / LeadInteraction
  models/audit.py         # 本地变更日志表
  services/audit.py       # record_change：合并后写变更日志，可切换为空实现
  services/lead_merge.py  # 合并保留规则与冲突
crm/dedup/lead.py         # 判重：时间窗口、评分、命中联系人与会员标记
crm/dedup/company.py      # 企业核心名函数（企业查重复用）
crm/dedup/text.py         # 手机号归一、trigram 相似度（SQLite 回退实现）
migrations/versions/0001_lead_dedup.py
tests/                    # pytest 用例（AC1–AC4 + 规则/权限/边界 + PG 集成）
scripts/ac_demo.py        # 通过 HTTP 接口重放四条验收场景，打印 PASS 行
docs/checks/ac-states.log # 测试运行生成的 AC 状态日志
evidence/                 # 本机真实执行日志
```

## 环境变量

| 名称 | 默认 | 说明 |
| --- | --- | --- |
| `CRM_DATABASE_URL` | `sqlite+pysqlite:///:memory:` | SQLAlchemy DSN；生产为 PostgreSQL 16 |
| `CRM_LEAD_DEDUP_DAYS` | `180` | 判重时间窗口（天），只比对窗口内创建的线索 |
| `CRM_LEAD_TRGM_THRESHOLD` | `0.7` | 企业名称 trigram 相似度阈值（70 分档） |
| `CRM_LEAD_MERGE_MAX` | `10` | 单次合并允许的被合并记录上限 |
| `CRM_AUDIT_CHANNEL` | `table` | `table` 写 `crm_change_log`；`stub` 时 `record_change` 为空实现 |
| `CRM_TEST_PG_DSN` | 空 | 设置后运行 PostgreSQL 集成用例；不设置则跳过 |

## 安装与运行

```bash
python -m pip install -r requirements.txt

# 初始化数据库（PostgreSQL 16，库需为 UTF-8 libc locale，见下节）
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<db-host>:<port>/<db>'
python -m alembic upgrade head

# 启动服务
export CRM_DATABASE_URL='postgresql+psycopg://<user>:<password>@<db-host>:<port>/<db>'
python -m uvicorn app.main:app --host <bind-host> --port <service-port>

# 单元测试（SQLite，无需数据库）
python -m pytest -q
# 期望：38 passed, 2 skipped

# 全量（含 PostgreSQL 集成用例）
export CRM_TEST_PG_DSN='postgresql+psycopg://<user>:<password>@<db-host>:<port>/<test-db>'
python -m pytest -q
# 期望：40 passed

# 四条验收场景的接口重放
python scripts/ac_demo.py
# 期望：12 行 PASS（共 13 行输出），末行 RESULT: PASS
```

`pg_trgm` 对 CJK 的分词依赖数据库 libc locale：必须用 UTF-8 locale 建库（例如 `LC_COLLATE='en_US.utf8' LC_CTYPE='en_US.utf8' TEMPLATE template0`）。在 C locale 下 `pg_trgm` 会把每个汉字当作分隔符，`similarity()` 恒为 0，70 分档永不命中。迁移脚本会执行 `CREATE EXTENSION IF NOT EXISTS pg_trgm`，需要建库账号具备该权限或由 DBA 预先安装。

## 判重规则（`crm/dedup/lead.py`）

只在同 `org_id`、`deleted_at IS NULL`、`created_at >= now - CRM_LEAD_DEDUP_DAYS` 的线索中比对，自身除外。

| 分数 | 条件 | match_type | 说明 |
| --- | --- | --- | --- |
| 100 | 归一化手机号相同 | `mobile` | 去空格、连字符、`+86`/`0086` 前缀后比较 |
| 90 | 企业核心名相同 | `core_name` | 复用 `crm/dedup/company.py` 的核心名函数：去括号内容、去空格与常见标点、去法律后缀（有限公司/有限责任公司/股份有限公司/集团/公司） |
| 70 | 企业名称 trigram 相似度 ≥ 阈值（默认 0.7） | `company_name` | PostgreSQL 上调用 `pg_trgm.similarity()`；SQLite 用 `crm/dedup/text.py` 的同公式回退实现（Jaccard 系数，集成测试校验两者一致） |

每个候选取最高档，候选按分数降序、创建时间升序返回。窗口边界含 180 天整（`>=`）；181 天前的线索不参与比对，软删除线索与跨 `org_id` 线索同样不参与。

命中已有联系人/会员企业时：

- 手机号命中 `crm_contact.mobile_norm` → `match_type=existing_contact`，`duplicate_hint` 带 `contact_id`、`company_id`，分数 100；
- 命中企业（核心名相同或名称相似度达阈值）且 `lifecycle_status` 为 `active` 或 `at_risk`，或命中联系人所属于这两类企业 → `is_existing_member=true`；
- `owner_user_id` 优先取候选线索负责人，其次取命中企业客户经理；
- 创建不被拦截：接口始终 201 返回线索，判重结果只放进响应 `duplicate_hint`。

`duplicate_hint` 结构：`{lead_id, match_type, score, owner_user_id, is_existing_member, contact_id, company_id}`；无任何命中时为 `null`。

## 合并保留规则（`POST /api/crm/leads/merge`）

| 字段 | 规则 |
| --- | --- |
| 准入 | `confirm=true`；`duplicate_ids` 1–10 个、不重复、不含主记录；权限码 `crm.lead.merge` |
| `status` | 主记录与被合并记录中推进最远者，顺序 `new < recycled < assigned < contacting < qualified`；主记录为 `converted` 时保持 `converted` |
| 冲突 | 被合并记录为 `converted` 时整体 409（`converted_lead_immutable`），不产生任何写入 |
| `owner_user_id` | 主记录有负责人则保留；否则取被合并记录中 `owner_assigned_at` 最早者（为空时按创建时间） |
| `initial_score` | 全部记录最大值 |
| `demand_summary` | 按 `created_at` 升序用「；」拼接非空值 |
| `source_detail` | 追加「合并来源：」+ 被合并记录 `source` 去重（按创建时间排序），保留原有备注 |
| `follow_up_due_at` | 开放线索（非 `converted`/`lost`）中最早的非空值 |
| 互动 | `crm_lead_interaction.lead_id` 改指向主记录 |
| 被合并记录 | 写 `merged_into_id` 并软删除（`deleted_at`），不再参与后续判重 |
| 审计 | 主记录写 `crm_change_log`（`action=merge`），`CRM_AUDIT_CHANNEL=stub` 时为空实现 |

## 接口

| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `POST /api/crm/leads` | `crm.lead.create` | 手工新建，返回 201 与 `duplicate_hint` |
| `POST /api/crm/leads/intake` | `crm.lead.create` | 入库接口，规则一致，`source` 默认 `intake` |
| `GET /api/crm/leads/{id}/duplicates` | `crm.lead.read` | 返回全部候选、命中联系人与会员标记 |
| `POST /api/crm/leads/merge` | `crm.lead.merge` | 合并，返回保留字段结果 |
| `GET /api/crm/leads/{id}` | `crm.lead.read` | 线索详情 |
| `GET /healthz` | 无 | 存活检查 |

请求示例（服务地址与端口按部署填写）：

```bash
curl -X POST 'http://<service-host>:<service-port>/api/crm/leads' \
  -H 'Content-Type: application/json' \
  -H 'X-User-Id: 22222222-2222-2222-2222-222222222222' \
  -H 'X-Org-Id: 11111111-1111-1111-1111-111111111111' \
  -H 'X-Perms: crm.lead.create,crm.lead.read,crm.lead.merge' \
  -d '{"name":"新线索","mobile":"138 0013 8000","company_name":"北京星辰科技有限公司"}'
```

## 依赖工单的接口桩（对接点）

- **S2-IAM**：`app/iam/stub.py` 从 `X-User-Id`、`X-Org-Id`、`X-Perms`（逗号分隔）解析身份与权限，无身份 401、缺权限 403。正式对接时把 `get_principal` 换成 IAM 网关校验（网关透传用户、组织与权限码），路由权限码不变：`crm.lead.create`、`crm.lead.read`、`crm.lead.merge`。
- **S2-AUDIT**：`app/services/audit.py` 的 `record_change` 是唯一审计入口，默认写本地 `crm_change_log` 表；`CRM_AUDIT_CHANNEL=stub` 时不落库，等价于未合入时的空实现。正式对接替换该函数体即可，调用方（合并服务）无需改动。
- **企业查重**：`crm/dedup/company.py` 的核心名函数供企业查重与线索判重共用；企业侧工单合入后保持函数签名不变。

## 测试与验收映射

| 验收条款 | 用例 |
| --- | --- |
| AC1 180 天内同手机号命中 100 分，181 天前不参与 | `tests/test_ac1_dedup_window.py` |
| AC2 手机号命中会员企业联系人 `is_existing_member=true` | `tests/test_ac2_existing_member.py` |
| AC3 `contacting` 并入 `new` 后主记录为 `contacting` | `tests/test_ac3_merge_status.py` |
| AC4 `converted` 作为被合并记录返回 409 | `tests/test_ac4_converted_conflict.py` |
| 评分与窗口细节 | `tests/test_dedup_scoring.py` |
| 合并保留规则 | `tests/test_merge_rules.py` |
| 权限与参数边界 | `tests/test_api_permissions.py` |
| PostgreSQL/pg_trgm 集成 | `tests/test_pg_trgm.py`（需 `CRM_TEST_PG_DSN`） |

时间冻结：接口通过 `get_now` 依赖取当前时间，测试覆盖该依赖以固定时钟；判重与合并函数均接受显式 `now`。

## 已知边界

- 判重窗口按 `created_at` 计算，不含未来时间线索；线索改名后 `company_core_name` 由创建时的规则写入，名称变更需同步重算（本单未含线索编辑接口）。
- `duplicate_hint` 是无状态计算结果，不落库；需要留痕时由 `crm_change_log` 或调用方记录。
- SQLite 仅用于测试：trigram 用 Python 实现同公式兜底，生产路径始终走 `pg_trgm`。
- `pgvector` 属于订单统一技术栈，本单不涉及向量检索，迁移未创建该扩展。