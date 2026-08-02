"""项目根路由，全部业务接口挂载在 /api/v1 下。"""
from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("materials.urls")),
]

# 全局 JSON 错误处理入口（Django 从 ROOT_URLCONF 读取）。
handler404 = "materials.views.handler404"
handler500 = "materials.views.handler500"
