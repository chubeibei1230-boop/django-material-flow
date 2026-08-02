"""服务层：封装材料、版本、审校、发布、撤回的全部业务规则。

视图层只做请求解析与响应组装，业务规则与状态流转集中在此处，
所有涉及多表写入的操作均在事务内完成。
"""
from django.db import transaction
from django.db.models import Count, Max, Q

from . import state_machine as sm
from .exceptions import ConflictError, NotFoundError, ValidationError
from .models import (
    Material,
    Publication,
    ReviewComment,
    Version,
    WithdrawalRecord,
)


# --------------------------------------------------------------------------- #
# 内部辅助
# --------------------------------------------------------------------------- #
# 进入 approved 前必须集齐通过结论的双角色。
REQUIRED_REVIEW_ROLES = ("content_reviewer", "compliance_reviewer")


def latest_review_status(version):
    """按角色取每个必需角色的最新审校结论。

    沿用 reviewer_role / decision 字段，不引入并行字段。
    返回形如 {"content_reviewer": "pass"|"reject"|None, ...}。
    """
    status = {role: None for role in REQUIRED_REVIEW_ROLES}
    # comments 默认按 -submitted_at, -id 排序，首次出现即该角色最新结论。
    for comment in version.comments.all():
        role = comment.reviewer_role
        if role in status and status[role] is None:
            status[role] = comment.decision
    return status


def _require_str(data, field):
    value = data.get(field)
    if value is None or (isinstance(value, str) and value.strip() == ""):
        raise ValidationError(f"字段 {field} 不能为空", details={"field": field})
    if not isinstance(value, str):
        raise ValidationError(f"字段 {field} 必须为字符串", details={"field": field})
    return value.strip()


def _get_material(material_id):
    try:
        return Material.objects.get(pk=material_id)
    except Material.DoesNotExist:
        raise NotFoundError("材料不存在", details={"material_id": material_id})


def _get_version(version_id):
    try:
        return Version.objects.select_related("material").get(pk=version_id)
    except Version.DoesNotExist:
        raise NotFoundError("版本不存在", details={"version_id": version_id})


def _transition(version, action):
    """按状态机执行流转，非法流转抛 409。"""
    target = sm.next_status(action, version.flow_status)
    if target is None:
        raise ConflictError(
            "INVALID_STATE_TRANSITION",
            f"当前状态 {version.flow_status} 不允许执行 {action}",
            details={
                "version_id": version.id,
                "current_status": version.flow_status,
                "action": action,
            },
        )
    version.flow_status = target


# --------------------------------------------------------------------------- #
# 序列化
# --------------------------------------------------------------------------- #
def serialize_material(material):
    return {
        "id": material.id,
        "material_code": material.material_code,
        "title": material.title,
        "target_role": material.target_role,
        "maintainer_name": material.maintainer_name,
        "business_line": material.business_line,
        "archived": material.archived,
    }


def serialize_version(version):
    return {
        "id": version.id,
        "material_id": version.material_id,
        "version_no": version.version_no,
        "summary": version.summary,
        "change_note": version.change_note,
        "flow_status": version.flow_status,
        "created_at": version.created_at.isoformat(),
    }


def serialize_comment(comment):
    return {
        "id": comment.id,
        "version_id": comment.version_id,
        "reviewer_name": comment.reviewer_name,
        "reviewer_role": comment.reviewer_role,
        "comment_text": comment.comment_text,
        "decision": comment.decision,
        "submitted_at": comment.submitted_at.isoformat(),
    }


def serialize_publication(publication):
    return {
        "id": publication.id,
        "version_id": publication.version_id,
        "published_at": publication.published_at.isoformat(),
        "publish_scope": publication.publish_scope,
        "publish_note": publication.publish_note,
        "active": publication.active,
    }


# --------------------------------------------------------------------------- #
# 材料
# --------------------------------------------------------------------------- #
@transaction.atomic
def create_material(data):
    material_code = _require_str(data, "material_code")
    if Material.objects.filter(material_code=material_code).exists():
        raise ConflictError(
            "DUPLICATE_MATERIAL_CODE",
            "材料编号已存在",
            details={"material_code": material_code},
        )
    material = Material.objects.create(
        material_code=material_code,
        title=_require_str(data, "title"),
        target_role=_require_str(data, "target_role"),
        maintainer_name=_require_str(data, "maintainer_name"),
        business_line=_require_str(data, "business_line"),
        archived=False,
    )
    return serialize_material(material)


@transaction.atomic
def archive_material(material_id):
    material = _get_material(material_id)
    if material.archived:
        raise ConflictError(
            "ALREADY_ARCHIVED",
            "材料已归档",
            details={"material_id": material_id},
        )
    material.archived = True
    material.save(update_fields=["archived"])
    return serialize_material(material)


# --------------------------------------------------------------------------- #
# 版本
# --------------------------------------------------------------------------- #
@transaction.atomic
def add_version(material_id, data):
    material = _get_material(material_id)
    if material.archived:
        raise ConflictError(
            "MATERIAL_ARCHIVED",
            "已归档材料不能新增版本",
            details={"material_id": material_id},
        )
    last_no = (
        Version.objects.filter(material=material)
        .order_by("-version_no")
        .values_list("version_no", flat=True)
        .first()
    )
    version = Version.objects.create(
        material=material,
        version_no=(last_no or 0) + 1,
        summary=data.get("summary", "") or "",
        change_note=data.get("change_note", "") or "",
        flow_status=sm.DRAFT,
    )
    return serialize_version(version)


@transaction.atomic
def submit_version(version_id):
    version = _get_version(version_id)
    if version.material.archived:
        raise ConflictError(
            "MATERIAL_ARCHIVED",
            "已归档材料不能送审",
            details={"material_id": version.material_id},
        )
    _transition(version, "submit")
    version.save(update_fields=["flow_status"])
    return serialize_version(version)


@transaction.atomic
def approve_version(version_id):
    version = _get_version(version_id)
    # 先校验状态边界：只有 under_review 才能批准。
    if not sm.can_transition("approve", version.flow_status):
        raise ConflictError(
            "INVALID_STATE_TRANSITION",
            f"当前状态 {version.flow_status} 不允许执行 approve",
            details={
                "version_id": version.id,
                "current_status": version.flow_status,
                "action": "approve",
            },
        )
    # 双角色审校：每个必需角色的最新结论都必须为 pass 才允许批准。
    review_status = latest_review_status(version)
    missing = [
        role
        for role in REQUIRED_REVIEW_ROLES
        if review_status[role] != ReviewComment.DECISION_PASS
    ]
    if missing:
        raise ConflictError(
            "MISSING_REVIEW_APPROVAL",
            "缺少必需角色的通过审校结论",
            details={
                "version_id": version_id,
                "missing_roles": missing,
                "review_status": review_status,
            },
        )
    _transition(version, "approve")
    version.save(update_fields=["flow_status"])
    return serialize_version(version)


@transaction.atomic
def reject_version(version_id):
    version = _get_version(version_id)
    _transition(version, "reject")
    version.save(update_fields=["flow_status"])
    return serialize_version(version)


@transaction.atomic
def add_comment(version_id, data):
    version = _get_version(version_id)
    if version.flow_status != sm.UNDER_REVIEW:
        raise ConflictError(
            "NOT_UNDER_REVIEW",
            "只有审校中的版本才能提交意见",
            details={"version_id": version_id, "current_status": version.flow_status},
        )
    decision = _require_str(data, "decision")
    valid = {c[0] for c in ReviewComment.DECISION_CHOICES}
    if decision not in valid:
        raise ValidationError(
            "decision 取值非法",
            details={"decision": decision, "allowed": sorted(valid)},
        )
    comment = ReviewComment.objects.create(
        version=version,
        reviewer_name=_require_str(data, "reviewer_name"),
        reviewer_role=_require_str(data, "reviewer_role"),
        comment_text=data.get("comment_text", "") or "",
        decision=decision,
    )
    # 任一意见驳回，版本自动回退到 draft 并保留全部意见历史。
    if decision == ReviewComment.DECISION_REJECT:
        version.flow_status = sm.DRAFT
        version.save(update_fields=["flow_status"])
    return serialize_comment(comment)


@transaction.atomic
def publish_version(version_id, data):
    version = _get_version(version_id)
    if version.material.archived:
        raise ConflictError(
            "MATERIAL_ARCHIVED",
            "已归档材料不能发布",
            details={"material_id": version.material_id},
        )
    _transition(version, "publish")
    # 保证同一材料仅一条有效发布流水：先失效旧发布。
    Publication.objects.filter(
        version__material=version.material, active=True
    ).update(active=False)
    version.save(update_fields=["flow_status"])
    publication = Publication.objects.create(
        version=version,
        publish_scope=data.get("publish_scope", "") or "",
        publish_note=data.get("publish_note", "") or "",
        active=True,
    )
    return serialize_publication(publication)


@transaction.atomic
def withdraw_version(version_id, data):
    version = _get_version(version_id)
    _transition(version, "withdraw")
    version.save(update_fields=["flow_status"])
    publication = (
        Publication.objects.filter(version=version, active=True)
        .order_by("-published_at")
        .first()
    )
    if publication:
        publication.active = False
        publication.save(update_fields=["active"])
    record = WithdrawalRecord.objects.create(
        version=version,
        publication=publication,
        reason=data.get("reason", "") or "",
    )
    return {
        "id": record.id,
        "version_id": record.version_id,
        "publication_id": record.publication_id,
        "withdrawn_at": record.withdrawn_at.isoformat(),
        "reason": record.reason,
        "flow_status": version.flow_status,
    }


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
def get_version_history(material_id):
    material = _get_material(material_id)
    versions = (
        Version.objects.filter(material=material)
        .order_by("-version_no")
        .prefetch_related("comments")
    )
    items = []
    for version in versions:
        payload = serialize_version(version)
        # 展示每个版本的最新双角色审校状态。
        payload["review_status"] = latest_review_status(version)
        items.append(payload)
    return {
        "material": serialize_material(material),
        "versions": items,
    }


def get_current_publication(material_id):
    material = _get_material(material_id)
    publication = (
        Publication.objects.filter(version__material=material, active=True)
        .select_related("version")
        .order_by("-published_at")
        .first()
    )
    if not publication:
        raise NotFoundError(
            "当前材料没有有效发布版本",
            details={"material_id": material_id},
        )
    version = publication.version
    return {
        "material": serialize_material(material),
        "publication": serialize_publication(publication),
        "version": serialize_version(version),
        # 显式返回所需字段：版本号、发布时间、发布范围、最近一次审校结论。
        "version_no": version.version_no,
        "published_at": publication.published_at.isoformat(),
        "publish_scope": publication.publish_scope,
        "review_status": latest_review_status(version),
    }


def list_publication_history(material_id):
    """查询材料的全部发布流水（含已失效），旧记录不删除，最新在前。"""
    material = _get_material(material_id)
    publications = (
        Publication.objects.filter(version__material=material)
        .select_related("version")
        .order_by("-published_at", "-id")
    )
    return {
        "material": serialize_material(material),
        "publications": [
            {
                **serialize_publication(p),
                "version_no": p.version.version_no,
            }
            for p in publications
        ],
    }


def stats_pending_by_business_line():
    """按业务线统计待审（under_review）版本数量。"""
    rows = (
        Version.objects.filter(flow_status=sm.UNDER_REVIEW)
        .values("material__business_line")
        .annotate(pending_count=Count("id"))
        .order_by("material__business_line")
    )
    return {
        "business_lines": [
            {
                "business_line": row["material__business_line"],
                "pending_count": row["pending_count"],
            }
            for row in rows
        ]
    }


def stats_business_lines():
    """按业务线统计材料积压与发布情况。

    同时读取材料、版本、发布流水三张表，而非仅按版本状态粗略计数：
      - draft_count           草稿版本数（version.flow_status=draft）
      - under_review_count    待审版本数（version.flow_status=under_review）
      - approved_count        已批准未发布版本数（version.flow_status=approved）
      - active_publication_count  当前有效发布材料数（按材料去重的 active 发布流水，
                                  归档材料不计入）
      - archived_count        已归档材料数（archived=True，仍计入）
      - last_published_at      该业务线最近一次发布时间（取发布流水最大 published_at）
    """
    # 业务线全集来自材料主档，保证没有版本/发布的业务线也会出现。
    business_lines = sorted(
        Material.objects.values_list("business_line", flat=True).distinct()
    )

    # 版本按业务线 + 状态计数。
    version_rows = (
        Version.objects.values("material__business_line", "flow_status").annotate(
            count=Count("id")
        )
    )
    version_counts = {}
    for row in version_rows:
        bl = row["material__business_line"]
        version_counts.setdefault(bl, {})[row["flow_status"]] = row["count"]

    # 归档材料数按业务线计。
    archived_rows = (
        Material.objects.filter(archived=True)
        .values("business_line")
        .annotate(count=Count("id"))
    )
    archived_counts = {row["business_line"]: row["count"] for row in archived_rows}

    # 当前有效发布材料数：active 发布流水，排除归档材料，按材料去重。
    active_pub_rows = (
        Publication.objects.filter(active=True, version__material__archived=False)
        .values("version__material__business_line")
        .annotate(material_count=Count("version__material", distinct=True))
    )
    active_pub_counts = {
        row["version__material__business_line"]: row["material_count"]
        for row in active_pub_rows
    }

    # 最近一次发布时间：按业务线取全部发布流水的最大 published_at。
    last_pub_rows = (
        Publication.objects.values("version__material__business_line").annotate(
            last_published_at=Max("published_at")
        )
    )
    last_pub = {
        row["version__material__business_line"]: row["last_published_at"]
        for row in last_pub_rows
    }

    result = []
    for bl in business_lines:
        counts = version_counts.get(bl, {})
        last = last_pub.get(bl)
        result.append(
            {
                "business_line": bl,
                "draft_count": counts.get(sm.DRAFT, 0),
                "under_review_count": counts.get(sm.UNDER_REVIEW, 0),
                "approved_count": counts.get(sm.APPROVED, 0),
                "active_publication_count": active_pub_counts.get(bl, 0),
                "archived_count": archived_counts.get(bl, 0),
                "last_published_at": last.isoformat() if last else None,
            }
        )
    return {"business_lines": result}


def consistency_check():
    """流程数据一致性自检，检查历史矛盾。

    检查项（按材料编号分组返回）：
      - MULTIPLE_ACTIVE_PUBLICATIONS  同一材料存在多条 active 发布流水
      - PUBLICATION_ON_NON_PUBLISHED  active 发布流水指向非 published 版本
      - ARCHIVED_WITH_UNDER_REVIEW    已归档材料下存在 under_review 版本
      - APPROVED_MISSING_REVIEW       approved/published 版本缺少双角色通过意见
      - WITHDRAWN_WITH_ACTIVE_PUBLICATION  withdrawn 版本仍挂有 active 发布流水
    """
    # 按材料聚合问题。
    issues_by_material = {}

    def _add(material, issue_type, detail):
        entry = issues_by_material.setdefault(
            material.id,
            {"material_id": material.id, "material_code": material.material_code,
             "issues": []},
        )
        entry["issues"].append({"issue_type": issue_type, **detail})

    materials = list(Material.objects.all())
    material_by_id = {m.id: m for m in materials}

    # 1) 多条 active 发布流水（按材料统计）。
    active_pub_rows = (
        Publication.objects.filter(active=True)
        .values("version__material")
        .annotate(count=Count("id"))
        .filter(count__gt=1)
    )
    for row in active_pub_rows:
        material = material_by_id.get(row["version__material"])
        if material:
            _add(
                material,
                "MULTIPLE_ACTIVE_PUBLICATIONS",
                {"active_count": row["count"]},
            )

    # 2) active 发布流水指向非 published 版本。
    bad_pubs = (
        Publication.objects.filter(active=True)
        .exclude(version__flow_status=sm.PUBLISHED)
        .select_related("version", "version__material")
    )
    for pub in bad_pubs:
        _add(
            pub.version.material,
            "PUBLICATION_ON_NON_PUBLISHED",
            {
                "publication_id": pub.id,
                "version_id": pub.version_id,
                "version_no": pub.version.version_no,
                "flow_status": pub.version.flow_status,
            },
        )

    # 3) 已归档材料下存在 under_review 版本。
    archived_reviewing = (
        Version.objects.filter(
            material__archived=True, flow_status=sm.UNDER_REVIEW
        ).select_related("material")
    )
    for version in archived_reviewing:
        _add(
            version.material,
            "ARCHIVED_WITH_UNDER_REVIEW",
            {"version_id": version.id, "version_no": version.version_no},
        )

    # 4) approved/published 版本缺少双角色通过意见。
    approved_versions = (
        Version.objects.filter(flow_status__in=[sm.APPROVED, sm.PUBLISHED])
        .select_related("material")
        .prefetch_related("comments")
    )
    for version in approved_versions:
        review_status = latest_review_status(version)
        missing = [
            role
            for role in REQUIRED_REVIEW_ROLES
            if review_status[role] != ReviewComment.DECISION_PASS
        ]
        if missing:
            _add(
                version.material,
                "APPROVED_MISSING_REVIEW",
                {
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "flow_status": version.flow_status,
                    "missing_roles": missing,
                },
            )

    # 5) withdrawn 版本仍挂有 active 发布流水。
    withdrawn_active = (
        Publication.objects.filter(
            active=True, version__flow_status=sm.WITHDRAWN
        ).select_related("version", "version__material")
    )
    for pub in withdrawn_active:
        _add(
            pub.version.material,
            "WITHDRAWN_WITH_ACTIVE_PUBLICATION",
            {
                "publication_id": pub.id,
                "version_id": pub.version_id,
                "version_no": pub.version.version_no,
            },
        )

    materials_with_issues = [
        issues_by_material[mid] for mid in sorted(issues_by_material)
    ]
    return {
        "consistent": len(materials_with_issues) == 0,
        "issue_count": sum(len(m["issues"]) for m in materials_with_issues),
        "materials": materials_with_issues,
    }
