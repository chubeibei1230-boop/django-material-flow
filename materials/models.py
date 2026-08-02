"""数据模型：材料主档、版本草稿、审校意见、发布流水、撤回记录。"""
from django.db import models

from .state_machine import DRAFT, FLOW_STATUS_CHOICES


class Material(models.Model):
    """材料主档。"""

    material_code = models.CharField(max_length=64, unique=True)
    title = models.CharField(max_length=255)
    target_role = models.CharField(max_length=128)
    maintainer_name = models.CharField(max_length=128)
    business_line = models.CharField(max_length=128)
    archived = models.BooleanField(default=False)

    class Meta:
        db_table = "material"
        ordering = ["id"]

    def __str__(self):
        return f"{self.material_code} - {self.title}"


class Version(models.Model):
    """版本草稿及其流转状态。"""

    material = models.ForeignKey(
        Material, on_delete=models.CASCADE, related_name="versions"
    )
    version_no = models.PositiveIntegerField()
    summary = models.CharField(max_length=255, blank=True, default="")
    change_note = models.TextField(blank=True, default="")
    flow_status = models.CharField(
        max_length=32, choices=FLOW_STATUS_CHOICES, default=DRAFT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "version"
        ordering = ["-version_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["material", "version_no"],
                name="uniq_material_version_no",
            )
        ]

    def __str__(self):
        return f"{self.material.material_code} v{self.version_no} ({self.flow_status})"


class ReviewComment(models.Model):
    """审校意见。"""

    DECISION_PASS = "pass"
    DECISION_REJECT = "reject"
    DECISION_CHOICES = [
        (DECISION_PASS, "通过"),
        (DECISION_REJECT, "驳回"),
    ]

    version = models.ForeignKey(
        Version, on_delete=models.CASCADE, related_name="comments"
    )
    reviewer_name = models.CharField(max_length=128)
    reviewer_role = models.CharField(max_length=128)
    comment_text = models.TextField(blank=True, default="")
    decision = models.CharField(max_length=16, choices=DECISION_CHOICES)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "review_comment"
        ordering = ["-submitted_at", "-id"]

    def __str__(self):
        return f"{self.reviewer_name}({self.reviewer_role}): {self.decision}"


class Publication(models.Model):
    """发布流水，同一材料仅一条 active=True。"""

    version = models.ForeignKey(
        Version, on_delete=models.CASCADE, related_name="publications"
    )
    published_at = models.DateTimeField(auto_now_add=True)
    publish_scope = models.CharField(max_length=128, blank=True, default="")
    publish_note = models.TextField(blank=True, default="")
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "publication"
        ordering = ["-published_at", "-id"]

    def __str__(self):
        return f"pub#{self.id} v{self.version_id} active={self.active}"


class WithdrawalRecord(models.Model):
    """撤回记录。"""

    version = models.ForeignKey(
        Version, on_delete=models.CASCADE, related_name="withdrawals"
    )
    publication = models.ForeignKey(
        Publication,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="withdrawals",
    )
    withdrawn_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "withdrawal_record"
        ordering = ["-withdrawn_at", "-id"]

    def __str__(self):
        return f"withdrawal v{self.version_id} @ {self.withdrawn_at}"
