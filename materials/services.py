"""业务服务层：所有写操作与聚合查询集中在此，视图只做参数解析与响应封装。"""

from django.db import transaction
from django.db.models import Count, Max, Q

from .models import (
    Material,
    MaterialVersion,
    PublishRecord,
    ReviewComment,
    WithdrawRecord,
)
from .state_machine import (
    STATUS_APPROVED,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
    STATUS_UNDER_REVIEW,
    STATUS_WITHDRAWN,
    FlowError,
    transit,
)


class ServiceError(Exception):
    """业务异常，视图层统一转换为标准错误响应。"""

    def __init__(self, error_code, message, details=None, http_status=400):
        self.error_code = error_code
        self.message = message
        self.details = details or {}
        self.http_status = http_status
        super().__init__(message)


def _get_material(material_id):
    try:
        return Material.objects.get(pk=material_id)
    except Material.DoesNotExist:
        raise ServiceError(
            "MATERIAL_NOT_FOUND",
            f"material {material_id} not found",
            {"material_id": material_id},
            http_status=404,
        )


def _get_version(version_id):
    try:
        return MaterialVersion.objects.select_related("material").get(pk=version_id)
    except MaterialVersion.DoesNotExist:
        raise ServiceError(
            "VERSION_NOT_FOUND",
            f"version {version_id} not found",
            {"version_id": version_id},
            http_status=404,
        )


def _require_fields(payload, fields):
    missing = [
        f for f in fields if payload.get(f) in (None, "")
    ]
    if missing:
        raise ServiceError(
            "VALIDATION_ERROR",
            "missing required fields",
            {"missing_fields": missing},
        )


def _transit_or_raise(version, target):
    try:
        return transit(version, target)
    except FlowError as exc:
        raise ServiceError(
            "INVALID_STATE_TRANSITION",
            str(exc),
            {"current_status": exc.current_status, "target_status": exc.target_status},
            http_status=409,
        )


def create_material(payload):
    _require_fields(
        payload,
        ["material_code", "title", "target_role", "maintainer_name", "business_line"],
    )
    if Material.objects.filter(material_code=payload["material_code"]).exists():
        raise ServiceError(
            "MATERIAL_CODE_DUPLICATED",
            "material_code already exists",
            {"material_code": payload["material_code"]},
            http_status=409,
        )
    return Material.objects.create(
        material_code=payload["material_code"],
        title=payload["title"],
        target_role=payload["target_role"],
        maintainer_name=payload["maintainer_name"],
        business_line=payload["business_line"],
    )


def archive_material(material_id):
    material = _get_material(material_id)
    if material.archived:
        raise ServiceError(
            "MATERIAL_ALREADY_ARCHIVED",
            "material already archived",
            {"material_id": material_id},
            http_status=409,
        )
    material.archived = True
    material.save(update_fields=["archived"])
    return material


def create_version(material_id, payload):
    material = _get_material(material_id)
    if material.archived:
        raise ServiceError(
            "MATERIAL_ARCHIVED",
            "archived material cannot add new version",
            {"material_id": material_id},
            http_status=409,
        )
    _require_fields(payload, ["version_no", "summary", "change_note"])
    if MaterialVersion.objects.filter(
        material=material, version_no=payload["version_no"]
    ).exists():
        raise ServiceError(
            "VERSION_NO_DUPLICATED",
            "version_no already exists for this material",
            {"version_no": payload["version_no"]},
            http_status=409,
        )
    return MaterialVersion.objects.create(
        material=material,
        version_no=payload["version_no"],
        summary=payload["summary"],
        change_note=payload["change_note"],
    )


def submit_for_review(version_id):
    version = _get_version(version_id)
    if version.material.archived:
        raise ServiceError(
            "MATERIAL_ARCHIVED",
            "archived material cannot flow",
            {"version_id": version_id},
            http_status=409,
        )
    return _transit_or_raise(version, STATUS_UNDER_REVIEW)


# 审校必需角色：两个角色均提交 pass 结论才允许批准
REQUIRED_REVIEWER_ROLES = ("content_reviewer", "compliance_reviewer")


def latest_review_status(version):
    """每个必需角色的最新审校结论：{role: decision or None}。"""
    status = {role: None for role in REQUIRED_REVIEWER_ROLES}
    comments = version.comments.filter(
        reviewer_role__in=REQUIRED_REVIEWER_ROLES
    ).order_by("id")
    for comment in comments:
        status[comment.reviewer_role] = comment.decision
    return status


@transaction.atomic
def add_comment(version_id, payload):
    version = _get_version(version_id)
    if version.flow_status != STATUS_UNDER_REVIEW:
        raise ServiceError(
            "INVALID_STATE_TRANSITION",
            "comments can only be submitted while under_review",
            {"current_status": version.flow_status},
            http_status=409,
        )
    _require_fields(
        payload, ["reviewer_name", "reviewer_role", "comment_text", "decision"]
    )
    if payload["reviewer_role"] not in REQUIRED_REVIEWER_ROLES:
        raise ServiceError(
            "VALIDATION_ERROR",
            "invalid reviewer_role",
            {
                "reviewer_role": payload["reviewer_role"],
                "allowed": list(REQUIRED_REVIEWER_ROLES),
            },
        )
    if payload["decision"] not in (
        ReviewComment.Decision.PASS,
        ReviewComment.Decision.REJECT,
    ):
        raise ServiceError(
            "VALIDATION_ERROR",
            "invalid decision",
            {
                "decision": payload["decision"],
                "allowed": [ReviewComment.Decision.PASS, ReviewComment.Decision.REJECT],
            },
        )
    comment = ReviewComment.objects.create(
        version=version,
        reviewer_name=payload["reviewer_name"],
        reviewer_role=payload["reviewer_role"],
        comment_text=payload["comment_text"],
        decision=payload["decision"],
    )
    # 任一角色提交驳回结论，版本立即回到 draft，意见历史保留
    if comment.decision == ReviewComment.Decision.REJECT:
        transit(version, STATUS_DRAFT)
    return comment, version


def approve_version(version_id):
    version = _get_version(version_id)
    if version.flow_status == STATUS_UNDER_REVIEW:
        review_status = latest_review_status(version)
        missing = [
            role
            for role, decision in review_status.items()
            if decision != ReviewComment.Decision.PASS
        ]
        if missing:
            raise ServiceError(
                "MISSING_REVIEW_APPROVAL",
                "both content_reviewer and compliance_reviewer must pass before approve",
                {"missing_roles": missing, "review_status": review_status},
                http_status=409,
            )
    return _transit_or_raise(version, STATUS_APPROVED)


def reject_version(version_id, payload):
    version = _get_version(version_id)
    version = _transit_or_raise(version, STATUS_DRAFT)
    # 驳回可附带说明，落为一条 reject 意见，便于追溯
    reason = (payload or {}).get("reason", "")
    if reason:
        ReviewComment.objects.create(
            version=version,
            reviewer_name=(payload or {}).get("reviewer_name", "system"),
            reviewer_role=(payload or {}).get("reviewer_role", "approver"),
            comment_text=reason,
            decision=ReviewComment.Decision.REJECT,
        )
    return version


@transaction.atomic
def publish_version(version_id, payload):
    version = _get_version(version_id)
    _require_fields(payload, ["publish_scope"])
    if version.material.archived:
        raise ServiceError(
            "MATERIAL_ARCHIVED",
            "archived material cannot publish",
            {"version_id": version_id},
            http_status=409,
        )
    version = _transit_or_raise(version, STATUS_PUBLISHED)
    # 同一材料仅保留一条有效发布流水
    PublishRecord.objects.filter(
        version__material=version.material, active=True
    ).update(active=False)
    record = PublishRecord.objects.create(
        version=version,
        publish_scope=payload["publish_scope"],
        publish_note=payload.get("publish_note", ""),
    )
    return version, record


@transaction.atomic
def withdraw_version(version_id, payload):
    version = _get_version(version_id)
    _require_fields(payload, ["operator_name"])
    version = _transit_or_raise(version, STATUS_WITHDRAWN)
    PublishRecord.objects.filter(version=version, active=True).update(active=False)
    record = WithdrawRecord.objects.create(
        version=version,
        operator_name=payload["operator_name"],
        withdraw_reason=payload.get("withdraw_reason", ""),
    )
    return version, record


def list_version_history(material_id):
    material = _get_material(material_id)
    versions = list(material.versions.order_by("-created_at", "-id"))
    for version in versions:
        version.review_status = latest_review_status(version)
    return versions


def get_current_publication(material_id):
    material = _get_material(material_id)
    record = (
        PublishRecord.objects.filter(version__material=material, active=True)
        .select_related("version", "version__material")
        .order_by("-published_at", "-id")
        .first()
    )
    if record is None:
        raise ServiceError(
            "PUBLICATION_NOT_FOUND",
            "no active publication for this material",
            {"material_id": material_id},
            http_status=404,
        )
    # 附带该版本最近一次双角色审校结论
    record.review_status = latest_review_status(record.version)
    return record


def list_publication_history(material_id):
    """全部发布流水（含已失效），新记录在前，不允许物理删除。"""
    material = _get_material(material_id)
    return list(
        PublishRecord.objects.filter(version__material=material)
        .select_related("version")
        .order_by("-published_at", "-id")
    )


def count_pending_reviews_by_business_line():
    """按业务线统计处于 under_review 状态的版本数量。"""
    rows = (
        MaterialVersion.objects.filter(flow_status=STATUS_UNDER_REVIEW)
        .values("material__business_line")
        .annotate(pending_count=Count("id"))
        .order_by("material__business_line")
    )
    return [
        {
            "business_line": row["material__business_line"],
            "pending_count": row["pending_count"],
        }
        for row in rows
    ]


def stats_by_business_line():
    """按业务线汇总积压与发布情况。

    口径（同时读取材料、版本、发布流水三张表）：
    - draft_count / pending_review_count / approved_unpublished_count:
      按版本 flow_status 分别统计 draft / under_review / approved 的版本数；
    - active_published_material_count: 存在 active 发布流水且未归档的材料数
      （以发布流水为准，而非版本 published 状态；归档材料不计入）；
    - archived_material_count: archived=True 的材料数（与发布情况无关）；
    - last_published_at: 该业务线全部发布流水中最近一次发布时间。
    """
    stats = {}

    def _entry(business_line):
        return stats.setdefault(
            business_line,
            {
                "business_line": business_line,
                "draft_count": 0,
                "pending_review_count": 0,
                "approved_unpublished_count": 0,
                "active_published_material_count": 0,
                "archived_material_count": 0,
                "last_published_at": None,
            },
        )

    # 版本状态计数（材料 -> 版本）
    status_field = {
        STATUS_DRAFT: "draft_count",
        STATUS_UNDER_REVIEW: "pending_review_count",
        STATUS_APPROVED: "approved_unpublished_count",
    }
    version_rows = (
        MaterialVersion.objects.values(
            "material__business_line", "flow_status"
        ).annotate(cnt=Count("id"))
    )
    for row in version_rows:
        field = status_field.get(row["flow_status"])
        if field:
            _entry(row["material__business_line"])[field] = row["cnt"]

    # 有效发布材料数（发布流水 active 且材料未归档，按材料去重）
    active_rows = (
        PublishRecord.objects.filter(active=True)
        .exclude(version__material__archived=True)
        .values("version__material__business_line")
        .annotate(cnt=Count("version__material", distinct=True))
    )
    for row in active_rows:
        _entry(row["version__material__business_line"])[
            "active_published_material_count"
        ] = row["cnt"]

    # 最近一次发布时间（含已失效流水，真实反映发布动作）
    last_rows = (
        PublishRecord.objects.values("version__material__business_line")
        .annotate(last=Max("published_at"))
    )
    for row in last_rows:
        _entry(row["version__material__business_line"])[
            "last_published_at"
        ] = row["last"]

    # 归档材料数 + 保证没有任何版本/发布的业务线也出现
    material_rows = Material.objects.values("business_line").annotate(
        archived_cnt=Count("id", filter=Q(archived=True))
    )
    for row in material_rows:
        _entry(row["business_line"])["archived_material_count"] = row[
            "archived_cnt"
        ]

    return [stats[key] for key in sorted(stats)]


def run_consistency_checks():
    """流程数据一致性自检，返回按材料编号分组的问题清单。

    检查项：
    1. MULTIPLE_ACTIVE_PUBLICATIONS   同一材料存在多条 active 发布流水
    2. PUBLICATION_ON_NON_PUBLISHED   active 发布流水指向非 published 版本
    3. ARCHIVED_WITH_UNDER_REVIEW     已归档材料下存在送审中版本
    4. APPROVED_WITHOUT_DUAL_PASS     approved/published 版本缺少双角色通过意见
    5. WITHDRAWN_WITH_ACTIVE_RECORD   撤回版本仍有 active 发布流水
    """
    issues = []

    def _report(material, check_type, message, details):
        issues.append(
            {
                "material_code": material.material_code,
                "check_type": check_type,
                "message": message,
                "details": details,
            }
        )

    # 1. 同一材料多条 active 发布流水
    dup_rows = (
        PublishRecord.objects.filter(active=True)
        .values("version__material")
        .annotate(cnt=Count("id"))
        .filter(cnt__gt=1)
    )
    for row in dup_rows:
        material = Material.objects.get(pk=row["version__material"])
        record_ids = list(
            PublishRecord.objects.filter(
                version__material=material, active=True
            ).values_list("id", flat=True)
        )
        _report(
            material,
            "MULTIPLE_ACTIVE_PUBLICATIONS",
            "material has multiple active publish records",
            {"publish_record_ids": record_ids, "active_count": row["cnt"]},
        )

    # 2. active 发布流水指向非 published 版本
    bad_records = (
        PublishRecord.objects.filter(active=True)
        .exclude(version__flow_status=STATUS_PUBLISHED)
        .select_related("version", "version__material")
    )
    for record in bad_records:
        _report(
            record.version.material,
            "PUBLICATION_ON_NON_PUBLISHED",
            "active publish record points to a non-published version",
            {
                "publish_record_id": record.id,
                "version_id": record.version_id,
                "version_status": record.version.flow_status,
            },
        )

    # 3. 已归档材料下存在送审中版本
    stuck_versions = MaterialVersion.objects.filter(
        material__archived=True, flow_status=STATUS_UNDER_REVIEW
    ).select_related("material")
    for version in stuck_versions:
        _report(
            version.material,
            "ARCHIVED_WITH_UNDER_REVIEW",
            "archived material has version stuck in under_review",
            {"version_id": version.id, "version_no": version.version_no},
        )

    # 4. approved/published 版本缺少双角色通过意见
    flowed_versions = MaterialVersion.objects.filter(
        flow_status__in=[STATUS_APPROVED, STATUS_PUBLISHED]
    ).select_related("material")
    for version in flowed_versions:
        review_status = latest_review_status(version)
        missing = [
            role
            for role, decision in review_status.items()
            if decision != ReviewComment.Decision.PASS
        ]
        if missing:
            _report(
                version.material,
                "APPROVED_WITHOUT_DUAL_PASS",
                "version reached approved/published without dual-role pass",
                {
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "flow_status": version.flow_status,
                    "missing_roles": missing,
                    "review_status": review_status,
                },
            )

    # 5. 撤回版本仍有 active 发布流水
    withdrawn_active = PublishRecord.objects.filter(
        active=True, version__flow_status=STATUS_WITHDRAWN
    ).select_related("version", "version__material")
    for record in withdrawn_active:
        _report(
            record.version.material,
            "WITHDRAWN_WITH_ACTIVE_RECORD",
            "withdrawn version still has an active publish record",
            {
                "publish_record_id": record.id,
                "version_id": record.version_id,
            },
        )

    # 按材料编号分组
    grouped = {}
    for issue in issues:
        grouped.setdefault(issue["material_code"], []).append(
            {k: v for k, v in issue.items() if k != "material_code"}
        )
    return {
        "consistent": not issues,
        "issue_count": len(issues),
        "materials": [
            {"material_code": code, "issues": grouped[code]}
            for code in sorted(grouped)
        ],
    }
