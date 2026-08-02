# django-material-flow

培训材料流转服务，面向培训负责人管理材料主档、版本草稿、审校意见、发布流水和撤回记录，重点考察 Django ORM、JSON API、状态机和历史聚合。

纯后端项目，仅提供 JSON API，数据库使用 SQLite，服务监听 **18104** 端口。

## 快速开始

```bash
pip install django==5.2.*
python manage.py migrate
python manage.py runserver 18104
```

运行测试：

```bash
python manage.py test
```

## 项目结构（分层组织）

```
config/                  # 项目配置（settings / urls / wsgi）
materials/
  models.py              # 模型层：材料主档、版本、意见、发布流水、撤回记录
  state_machine.py       # 状态机：合法状态与状态迁移表
  services.py            # 服务层：全部写操作与聚合查询
  views.py               # 视图层：参数解析、响应封装、统一错误格式
  urls.py                # 路由
  migrations/            # 数据库迁移
  tests.py               # API 与流程测试
```

## 领域模型

| 模型 | 关键字段 |
| --- | --- |
| Material | material_code, title, target_role, maintainer_name, business_line, archived |
| MaterialVersion | material_id, version_no, summary, change_note, flow_status, created_at |
| ReviewComment | version_id, reviewer_name, reviewer_role, comment_text, decision, submitted_at |
| PublishRecord | version_id, published_at, publish_scope, publish_note, active |
| WithdrawRecord | version_id, withdrawn_at, withdraw_reason, operator_name |

## 状态机

版本状态仅允许：`draft`、`under_review`、`approved`、`published`、`withdrawn`。

```
draft --送审--> under_review --批准--> approved --发布--> published --撤回--> withdrawn
                   |
                   +--驳回--> draft（可再次送审）
```

所有迁移在 `state_machine.py` 的 `TRANSITIONS` 中集中定义，非法迁移返回 409。

## API 一览

所有路径以 `/api/v1` 开头，字段统一 snake_case。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | /api/v1/materials | 创建材料 |
| POST | /api/v1/materials/{material_id}/archive | 归档材料（归档后禁止新增版本/送审/发布，历史查询仍可用） |
| POST | /api/v1/materials/{material_id}/versions | 新增版本（初始为 draft） |
| GET | /api/v1/materials/{material_id}/version-history | 查询材料版本历史 |
| GET | /api/v1/materials/{material_id}/current-publication | 查询当前有效发布版本（含材料信息、版本号、发布时间、发布范围、最近审校结论） |
| GET | /api/v1/materials/{material_id}/publication-history | 查询全部发布流水（含已失效，新记录在前） |
| POST | /api/v1/versions/{version_id}/submit | 送审（draft → under_review） |
| POST | /api/v1/versions/{version_id}/comments | 提交审校意见（仅 under_review；任一角色 reject 即自动回到 draft） |
| POST | /api/v1/versions/{version_id}/approve | 批准（under_review → approved，需双角色均 pass） |
| POST | /api/v1/versions/{version_id}/reject | 驳回（under_review → draft，可附 reason） |
| POST | /api/v1/versions/{version_id}/publish | 发布（approved → published，同材料仅一条有效发布流水） |
| POST | /api/v1/versions/{version_id}/withdraw | 撤回（published → withdrawn，同时关闭发布流水） |
| GET | /api/v1/stats/pending-reviews | 按业务线统计待审（under_review）数量 |
| GET | /api/v1/stats/business-lines | 按业务线汇总积压与发布情况（口径见下文） |
| GET | /api/v1/consistency-check | 流程数据一致性自检（按材料编号分组返回问题） |

### 请求示例

```bash
# 创建材料
curl -X POST http://127.0.0.1:18104/api/v1/materials \
  -H "Content-Type: application/json" \
  -d '{"material_code":"M-001","title":"新员工培训手册","target_role":"new_employee","maintainer_name":"张三","business_line":"sales"}'

# 新增版本
curl -X POST http://127.0.0.1:18104/api/v1/materials/1/versions \
  -H "Content-Type: application/json" \
  -d '{"version_no":"v1.0","summary":"初版","change_note":"首次编写"}'

# 送审 → 提交意见 → 批准 → 发布
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/submit
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/comments \
  -H "Content-Type: application/json" \
  -d '{"reviewer_name":"王五","reviewer_role":"审校","comment_text":"内容无误","decision":"pass"}'
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/approve
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/publish \
  -H "Content-Type: application/json" \
  -d '{"publish_scope":"all","publish_note":"全员发布"}'

# 撤回
curl -X POST http://127.0.0.1:18104/api/v1/versions/1/withdraw \
  -H "Content-Type: application/json" \
  -d '{"operator_name":"李四","withdraw_reason":"内容过期"}'

# 按业务线统计待审数量
curl http://127.0.0.1:18104/api/v1/stats/pending-reviews
```

## 错误响应

所有错误（含 404 未匹配路由、405 方法不允许、500 内部错误）统一返回 JSON，不暴露 Django 默认 HTML 错误页：

```json
{
  "error_code": "INVALID_STATE_TRANSITION",
  "message": "cannot transit from draft to approved",
  "details": {"current_status": "draft", "target_status": "approved"}
}
```

常见 error_code：

| error_code | HTTP 状态 | 场景 |
| --- | --- | --- |
| INVALID_JSON | 400 | 请求体不是合法 JSON |
| VALIDATION_ERROR | 400 | 缺少必填字段或字段取值非法 |
| NOT_FOUND | 404 | 路由未匹配 |
| MATERIAL_NOT_FOUND / VERSION_NOT_FOUND | 404 | 资源不存在 |
| PUBLICATION_NOT_FOUND | 404 | 材料当前无有效发布 |
| METHOD_NOT_ALLOWED | 405 | HTTP 方法不允许 |
| MATERIAL_CODE_DUPLICATED / VERSION_NO_DUPLICATED | 409 | 唯一性冲突 |
| MATERIAL_ARCHIVED / MATERIAL_ALREADY_ARCHIVED | 409 | 归档状态冲突（归档后禁止新增版本/送审/发布） |
| INVALID_STATE_TRANSITION | 409 | 状态机非法迁移 |
| MISSING_REVIEW_APPROVAL | 409 | 批准时双角色审校未全部通过 |
| INTERNAL_ERROR | 500 | 未捕获的服务端异常 |

## 流程状态边界

- 只有 `draft` 能送审；只有 `under_review` 能批准或驳回；只有 `approved` 能发布。
- `published` 撤回后进入 `withdrawn`，终态，不能再次批准或发布。
- 材料归档后：不能新增版本、不能送审、不能发布；版本历史与当前发布查询仍可用。

## 一致性自检

`GET /api/v1/consistency-check` 扫描流程数据中的历史矛盾（只读，不修复），返回按材料编号分组的问题清单：

```json
{
  "consistent": false,
  "issue_count": 2,
  "materials": [
    {
      "material_code": "M-001",
      "issues": [
        {
          "check_type": "MULTIPLE_ACTIVE_PUBLICATIONS",
          "message": "material has multiple active publish records",
          "details": {"publish_record_ids": [1, 2], "active_count": 2}
        }
      ]
    }
  ]
}
```

| check_type | 检查内容 |
| --- | --- |
| MULTIPLE_ACTIVE_PUBLICATIONS | 同一材料存在多条 active 发布流水 |
| PUBLICATION_ON_NON_PUBLISHED | active 发布流水指向非 published 状态的版本 |
| ARCHIVED_WITH_UNDER_REVIEW | 已归档材料下仍存在 under_review 版本 |
| APPROVED_WITHOUT_DUAL_PASS | approved/published 版本缺少双角色（content/compliance）通过意见 |
| WITHDRAWN_WITH_ACTIVE_RECORD | withdrawn 版本仍存在 active 发布流水 |

无问题时返回 `{"consistent": true, "issue_count": 0, "materials": []}`；无问题的材料不出现在 `materials` 中。

## 业务线统计口径

`GET /api/v1/stats/business-lines` 同时读取**材料、版本、发布流水**三张表，逐业务线返回：

| 字段 | 口径 |
| --- | --- |
| draft_count | flow_status=draft 的**版本**数 |
| pending_review_count | flow_status=under_review 的**版本**数 |
| approved_unpublished_count | flow_status=approved 的**版本**数（已批准未发布） |
| active_published_material_count | 存在 `active=true` 发布流水且**未归档**的**材料**数（按材料去重） |
| archived_material_count | archived=True 的**材料**数（与发布情况无关，始终计入） |
| last_published_at | 该业务线全部发布流水（含已失效）中最近一次 `published_at`，无发布为 `null` |

**`active` 发布流水与版本 `published` 状态的区别**：

- 版本 `published` 是**版本生命周期状态**，由状态机驱动（approved → published → withdrawn），描述"这个版本走到哪一步"。
- 发布流水 `active` 是**发布有效位**，描述"这次发布动作当前是否生效"。发布新版本时旧流水自动置为 `active=false` 但记录保留；撤回时对应流水也置为 `false`。
- 两者并不总一致：一个版本处于 `published` 状态但其流水已因新版本发布而作废（active=false）；统计"当前有效发布"必须看流水 `active`，不能按版本状态粗略计数。
- 归档材料即使有 `active` 流水，也不计入 `active_published_material_count`，但始终计入 `archived_material_count`。

## 发布唯一性

- 同一材料始终只有一条 `active=true` 的发布流水：发布新版本时，旧流水在事务内自动置为 `active=false`，**只作废不删除**，保证可追溯。
- 发布流水响应携带 `version_no`；`current-publication` 返回材料信息、版本号、发布时间、发布范围与最近一次双角色审校结论：

```json
{
  "material": {"material_code": "M-001", "business_line": "sales", "...": "..."},
  "version": {"version_no": "v2.0", "flow_status": "published", "...": "..."},
  "publication": {
    "version_no": "v2.0",
    "published_at": "2026-08-02T02:00:00+00:00",
    "publish_scope": "all",
    "active": true
  },
  "review_status": {"content_reviewer": "pass", "compliance_reviewer": "pass"}
}
```

- `publication-history` 返回该材料全部发布流水（新记录在前，含 `active` 标记），用于审计回溯。

## 多角色审校规则

沿用 `reviewer_role` 与 `decision` 字段，不新增并行字段：

- `reviewer_role` 只允许 `content_reviewer`（内容审校）与 `compliance_reviewer`（合规审校）。
- `decision` 只允许 `pass` / `reject`。
- 批准门禁：`content_reviewer` 与 `compliance_reviewer` 的**最新结论**均为 `pass` 时才允许 `under_review → approved`，否则返回 409 `MISSING_REVIEW_APPROVAL`（details 带 `missing_roles` 与当前 `review_status`）。
- 任一角色提交 `reject` 意见后，版本立即自动回到 `draft`，全部意见历史保留，修改后可重新送审。
- 版本历史接口每个版本附带 `review_status`，展示两个角色的最新审校结论（无意见时为 `null`）：

```json
{
  "version_id": 1,
  "version_no": "v1.0",
  "flow_status": "under_review",
  "review_status": {"content_reviewer": "pass", "compliance_reviewer": null}
}
```
