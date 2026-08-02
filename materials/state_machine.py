"""版本状态机。

版本状态只允许 draft、under_review、approved、published、withdrawn。
状态流转路径：
    draft        --送审-->  under_review
    under_review --批准-->  approved
    under_review --驳回-->  draft
    approved     --发布-->  published
    published    --撤回-->  withdrawn
"""

DRAFT = "draft"
UNDER_REVIEW = "under_review"
APPROVED = "approved"
PUBLISHED = "published"
WITHDRAWN = "withdrawn"

FLOW_STATUS_CHOICES = [
    (DRAFT, "草稿"),
    (UNDER_REVIEW, "审校中"),
    (APPROVED, "已批准"),
    (PUBLISHED, "已发布"),
    (WITHDRAWN, "已撤回"),
]

ALL_STATUSES = {DRAFT, UNDER_REVIEW, APPROVED, PUBLISHED, WITHDRAWN}

# 每个动作允许的“起始状态 -> 目标状态”。
TRANSITIONS = {
    "submit": {DRAFT: UNDER_REVIEW},
    "approve": {UNDER_REVIEW: APPROVED},
    "reject": {UNDER_REVIEW: DRAFT},
    "publish": {APPROVED: PUBLISHED},
    "withdraw": {PUBLISHED: WITHDRAWN},
}


def can_transition(action, current_status):
    """判断某动作在当前状态下是否允许流转。"""
    return current_status in TRANSITIONS.get(action, {})


def next_status(action, current_status):
    """返回流转后的目标状态，不允许则返回 None。"""
    return TRANSITIONS.get(action, {}).get(current_status)
