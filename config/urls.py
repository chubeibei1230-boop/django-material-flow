from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("materials.urls")),
]

# 统一 JSON 错误页，避免暴露 Django 默认 HTML 错误页
handler404 = "materials.views.json_404"
handler500 = "materials.views.json_500"
