"""版本流转状态机。

集中定义合法状态与允许的状态迁移，服务层只能经由本模块完成流转。
"""

from .models import MaterialVersion


class FlowError(Exception):
    """状态迁移非法时抛出。"""

    def __init__(self, current_status, target_status):
        self.current_status = current_status
        self.target_status = target_status
        super().__init__(
            f"cannot transit from {current_status} to {target_status}"
        )


STATUS_DRAFT = MaterialVersion.FlowStatus.DRAFT
STATUS_UNDER_REVIEW = MaterialVersion.FlowStatus.UNDER_REVIEW
STATUS_APPROVED = MaterialVersion.FlowStatus.APPROVED
STATUS_PUBLISHED = MaterialVersion.FlowStatus.PUBLISHED
STATUS_WITHDRAWN = MaterialVersion.FlowStatus.WITHDRAWN

# 允许的状态迁移表: 当前状态 -> 目标状态集合
TRANSITIONS = {
    STATUS_DRAFT: {STATUS_UNDER_REVIEW},
    STATUS_UNDER_REVIEW: {STATUS_APPROVED, STATUS_DRAFT},
    STATUS_APPROVED: {STATUS_PUBLISHED},
    STATUS_PUBLISHED: {STATUS_WITHDRAWN},
    STATUS_WITHDRAWN: set(),
}


def transit(version, target_status):
    """校验并执行状态迁移，非法时抛出 FlowError。"""
    allowed = TRANSITIONS.get(version.flow_status, set())
    if target_status not in allowed:
        raise FlowError(version.flow_status, target_status)
    version.flow_status = target_status
    version.save(update_fields=["flow_status"])
    return version
