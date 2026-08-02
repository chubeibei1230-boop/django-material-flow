from django.db import models


class Material(models.Model):
    material_code = models.CharField(max_length=64, unique=True)
    title = models.CharField(max_length=255)
    target_role = models.CharField(max_length=64)
    maintainer_name = models.CharField(max_length=64)
    business_line = models.CharField(max_length=64)
    archived = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.material_code} {self.title}"


class MaterialVersion(models.Model):
    class FlowStatus(models.TextChoices):
        DRAFT = "draft"
        UNDER_REVIEW = "under_review"
        APPROVED = "approved"
        PUBLISHED = "published"
        WITHDRAWN = "withdrawn"

    material = models.ForeignKey(
        Material, on_delete=models.CASCADE, related_name="versions"
    )
    version_no = models.CharField(max_length=32)
    summary = models.CharField(max_length=255, blank=True, default="")
    change_note = models.TextField(blank=True, default="")
    flow_status = models.CharField(
        max_length=16,
        choices=FlowStatus.choices,
        default=FlowStatus.DRAFT,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("material", "version_no")
        ordering = ["-id"]

    def __str__(self):
        return f"{self.material.material_code}@{self.version_no}"


class ReviewComment(models.Model):
    class Decision(models.TextChoices):
        PENDING = "pending"
        PASS = "pass"
        REJECT = "reject"

    version = models.ForeignKey(
        MaterialVersion, on_delete=models.CASCADE, related_name="comments"
    )
    reviewer_name = models.CharField(max_length=64)
    reviewer_role = models.CharField(max_length=64)
    comment_text = models.TextField()
    decision = models.CharField(
        max_length=16, choices=Decision.choices, default=Decision.PENDING
    )
    submitted_at = models.DateTimeField(auto_now_add=True)


class PublishRecord(models.Model):
    version = models.ForeignKey(
        MaterialVersion, on_delete=models.CASCADE, related_name="publish_records"
    )
    published_at = models.DateTimeField(auto_now_add=True)
    publish_scope = models.CharField(max_length=64)
    publish_note = models.TextField(blank=True, default="")
    active = models.BooleanField(default=True)


class WithdrawRecord(models.Model):
    version = models.ForeignKey(
        MaterialVersion, on_delete=models.CASCADE, related_name="withdraw_records"
    )
    withdrawn_at = models.DateTimeField(auto_now_add=True)
    withdraw_reason = models.TextField(blank=True, default="")
    operator_name = models.CharField(max_length=64)
