"""materials 应用路由，全部挂载在 /api/v1 之下。"""
from django.urls import path

from . import views

urlpatterns = [
    # 材料
    path("materials", views.materials_collection),
    path("materials/<int:material_id>/archive", views.archive_material),
    # 版本
    path("materials/<int:material_id>/versions", views.versions_collection),
    path("versions/<int:version_id>/submit", views.submit_version),
    path("versions/<int:version_id>/approve", views.approve_version),
    path("versions/<int:version_id>/reject", views.reject_version),
    path("versions/<int:version_id>/comments", views.comments_collection),
    path("versions/<int:version_id>/publish", views.publish_version),
    path("versions/<int:version_id>/withdraw", views.withdraw_version),
    # 查询
    path("materials/<int:material_id>/version-history", views.version_history),
    path("materials/<int:material_id>/current-publication", views.current_publication),
    path("materials/<int:material_id>/publication-history", views.publication_history),
    path("stats/pending-by-business-line", views.stats_pending_by_business_line),
    path("stats/business-lines", views.stats_business_lines),
    path("consistency-check", views.consistency_check),
]
