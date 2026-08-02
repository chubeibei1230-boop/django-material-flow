# django-material-flow

培训材料流转服务，面向培训负责人管理**材料主档、版本草稿、审校意见、发布流水和撤回记录**。
纯后端 Django 项目，只提供 JSON API，使用 SQLite 存储，监听 **18104** 端口。

---

## 快速开始

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver 18104
```

运行测试：

```bash
python manage.py test materials
```

---

## 分层结构

```
django-material-flow/
├── manage.py
├── requirements.txt
├── config/                     # 项目配置
│   ├── settings.py             # SQLite / 18104 / JSON 错误入口
│   ├── urls.py                 # 根路由 + handler404/handler500
│   ├── wsgi.py / asgi.py
├── materials/                  # 业务应用
│   ├── models.py               # 材料 / 版本 / 意见 / 发布 / 撤回 五张表
│   ├── state_machine.py        # 版本状态机（流转规则集中定义）
│   ├── services.py             # 服务层：全部业务规则与事务
│   ├── exceptions.py           # 业务异常 -> 统一错误响应
│   ├── views.py                # 请求解析 / 响应组装 / 错误处理
│   ├── urls.py                 # /api/v1 路由
│   ├── migrations/             # 数据库迁移
│   └── tests.py                # 端到端测试
```

分层职责：**视图层**只做 JSON 解析与响应组装；**服务层**承载业务规则与事务；
**状态机**集中定义版本流转；**模型层**负责持久化。

---

## 通用约定

- 所有接口路径以 `/api/v1` 开头。
- 请求体与响应体字段统一使用 **snake_case**。
- 错误响应固定结构：

  ```json
  {"error_code": "...", "message": "...", "details": {...}}
  ```

---

## 数据模型

| 模型 | 字段 |
| --- | --- |
| 材料 Material | `material_code`、`title`、`target_role`、`maintainer_name`、`business_line`、`archived` |
| 版本 Version | `material_id`、`version_no`、`summary`、`change_note`、`flow_status`、`created_at` |
| 意见 ReviewComment | `version_id`、`reviewer_name`、`reviewer_role`、`comment_text`、`decision`、`submitted_at` |
| 发布流水 Publication | `version_id`、`published_at`、`publish_scope`、`publish_note`、`active` |
| 撤回记录 WithdrawalRecord | `version_id`、`publication_id`、`withdrawn_at`、`reason` |

---

## 版本状态机

版本状态只允许：`draft`、`under_review`、`approved`、`published`、`withdrawn`。

```
draft ──submit──▶ under_review ──approve──▶ approved ──publish──▶ published ──withdraw──▶ withdrawn
                       │
                       └──reject──▶ draft
```

- 非法流转返回 `409 INVALID_STATE_TRANSITION`。
- 审校意见 `decision=reject` 时，版本**自动回退到 draft** 并保留全部意见历史。
- **多角色审校**：版本进入 `under_review` 后，必须 `content_reviewer` 与 `compliance_reviewer`
  两个角色的**最新结论都为 `pass`** 才能批准，否则返回 `409 MISSING_REVIEW_APPROVAL`
  （`details.missing_roles` 列出缺失角色）。任一角色提交 `reject` 即回退到 `draft`。
  该规则复用 `reviewer_role` / `decision` 字段，不引入并行字段。
- 发布时保证**同一材料仅一条 `active=True` 发布流水**（旧发布自动失效）。

### 发布唯一性

同一材料始终只有一个当前有效版本：

- 发布新版本时，若已有 `active=True` 发布流水，会在同一事务内先将其 `active` 置为
  `False`，再写入新流水（复用 `active` 字段与版本状态，**绝不删除旧记录**）。
- `GET /current-publication` 返回材料信息、`version_no`、`published_at`、`publish_scope`
  及最近一次审校结论 `review_status`。
- `GET /publication-history` 返回全部发布流水（含已失效记录），最新在前，供历史追溯。

---

## 接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/materials` | 创建材料 |
| POST | `/api/v1/materials/{material_id}/archive` | 归档材料 |
| POST | `/api/v1/materials/{material_id}/versions` | 新增版本（自动递增 version_no） |
| POST | `/api/v1/versions/{version_id}/submit` | 送审 draft → under_review |
| POST | `/api/v1/versions/{version_id}/comments` | 提交审校意见 |
| POST | `/api/v1/versions/{version_id}/approve` | 批准 under_review → approved |
| POST | `/api/v1/versions/{version_id}/reject` | 驳回 under_review → draft |
| POST | `/api/v1/versions/{version_id}/publish` | 发布 approved → published |
| POST | `/api/v1/versions/{version_id}/withdraw` | 撤回 published → withdrawn |
| GET | `/api/v1/materials/{material_id}/version-history` | 查询材料版本历史 |
| GET | `/api/v1/materials/{material_id}/current-publication` | 查询当前有效发布版本 |
| GET | `/api/v1/materials/{material_id}/publication-history` | 查询全部发布流水（含已失效） |
| GET | `/api/v1/stats/pending-by-business-line` | 按业务线统计待审数量 |
| GET | `/api/v1/stats/business-lines` | 按业务线统计积压与发布情况 |
| GET | `/api/v1/consistency-check` | 流程数据一致性自检 |

### 请求示例

创建材料：

```bash
curl -X POST http://127.0.0.1:18104/api/v1/materials \
  -H "Content-Type: application/json" \
  -d '{"material_code":"MAT-001","title":"入职手册","target_role":"新员工","maintainer_name":"张三","business_line":"finance"}'
```

提交意见：

```bash
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/comments \
  -H "Content-Type: application/json" \
  -d '{"reviewer_name":"李四","reviewer_role":"content_reviewer","comment_text":"ok","decision":"pass"}'
```

按业务线统计待审数量（仅统计 `under_review` 版本）：

```json
{"business_lines": [{"business_line": "finance", "pending_count": 2}]}
```

版本历史每个版本附带最新双角色审校状态 `review_status`：

```json
{"version_no": 1, "flow_status": "under_review",
 "review_status": {"content_reviewer": "pass", "compliance_reviewer": null}}
```

### 业务线统计口径

`GET /api/v1/stats/business-lines` 同时读取材料、版本、发布流水三张表，
每条业务线返回：

```json
{"business_lines": [{
  "business_line": "finance",
  "draft_count": 1,
  "under_review_count": 1,
  "approved_count": 1,
  "active_publication_count": 1,
  "archived_count": 0,
  "last_published_at": "2026-08-02T10:00:00+00:00"
}]}
```

| 字段 | 口径 |
| --- | --- |
| `draft_count` | 版本 `flow_status=draft` 数量 |
| `under_review_count` | 版本 `flow_status=under_review` 数量 |
| `approved_count` | 版本 `flow_status=approved`（已批准未发布）数量 |
| `active_publication_count` | **发布流水 `active=True`** 的材料数（按材料去重，**归档材料不计入**） |
| `archived_count` | 材料 `archived=True` 数量（归档材料仍计入此项） |
| `last_published_at` | 该业务线发布流水最大 `published_at`，无则为 `null` |

> **`publication.active` 与版本 `published` 状态的区别**
> - 版本的 `flow_status=published` 只表示该**版本**曾走到发布状态，是版本自身的生命周期标记；
>   版本撤回后会变为 `withdrawn`。
> - 发布流水的 `active=True` 表示该条**发布记录**是材料当前对外生效的唯一版本。
>   同一材料每次发布新版本，旧发布流水 `active` 会被置为 `False`（记录保留不删除）。
> - 因此“当前有效发布材料数”必须以**发布流水 `active=True` 且材料未归档**为准，
>   而不能简单地数 `flow_status=published` 的版本——后者会把已被新版本取代、
>   或所属材料已归档的旧版本错误计入。归档不改变历史发布记录，故 `last_published_at`
>   仍保留归档前的发布时间。

### 一致性自检

`GET /api/v1/consistency-check` 检查流程数据是否存在历史矛盾，结果**按材料编号分组**返回：

```json
{
  "consistent": false,
  "issue_count": 2,
  "materials": [
    {"material_id": 1, "material_code": "MAT-001", "issues": [
      {"issue_type": "MULTIPLE_ACTIVE_PUBLICATIONS", "active_count": 2},
      {"issue_type": "WITHDRAWN_WITH_ACTIVE_PUBLICATION",
       "publication_id": 3, "version_id": 1, "version_no": 1}
    ]}
  ]
}
```

数据干净时 `consistent=true`、`issue_count=0`、`materials=[]`。检查项：

| issue_type | 含义 |
| --- | --- |
| `MULTIPLE_ACTIVE_PUBLICATIONS` | 同一材料存在多条 `active=True` 发布流水 |
| `PUBLICATION_ON_NON_PUBLISHED` | `active` 发布流水指向非 `published` 版本 |
| `ARCHIVED_WITH_UNDER_REVIEW` | 已归档材料下存在 `under_review` 版本 |
| `APPROVED_MISSING_REVIEW` | `approved`/`published` 版本缺少双角色通过意见 |
| `WITHDRAWN_WITH_ACTIVE_PUBLICATION` | `withdrawn` 版本仍挂有 `active` 发布流水 |

---

## 错误码

| error_code | HTTP | 场景 |
| --- | --- | --- |
| `VALIDATION_ERROR` | 400 | 必填字段缺失 / 取值非法 |
| `INVALID_JSON` | 400 | 请求体非合法 JSON |
| `NOT_FOUND` | 404 | 材料 / 版本 / 有效发布不存在，或路由不存在 |
| `METHOD_NOT_ALLOWED` | 405 | HTTP 方法不支持 |
| `DUPLICATE_MATERIAL_CODE` | 409 | 材料编号重复 |
| `ALREADY_ARCHIVED` | 409 | 材料已归档 |
| `MATERIAL_ARCHIVED` | 409 | 已归档材料不能新增版本 / 发布 |
| `INVALID_STATE_TRANSITION` | 409 | 版本状态不允许该动作 |
| `MISSING_REVIEW_APPROVAL` | 409 | 缺少必需角色的通过审校结论 |
| `NOT_UNDER_REVIEW` | 409 | 非审校中版本提交意见 |
| `INTERNAL_ERROR` | 500 | 服务器内部错误 |
