"""视图层：解析 JSON 请求、调用服务层、输出 snake_case 响应与统一错误格式。"""

import json
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import services


def _error_response(error_code, message, details=None, http_status=400):
    return JsonResponse(
        {
            "error_code": error_code,
            "message": message,
            "details": details or {},
        },
        status=http_status,
    )


def json_404(request, exception=None):
    """全局 404：未匹配路由统一返回 JSON。"""
    return _error_response(
        "NOT_FOUND", "resource not found", {"path": request.path}, 404
    )


def json_500(request):
    """全局 500：未捕获异常统一返回 JSON。"""
    return _error_response("INTERNAL_ERROR", "internal server error", {}, 500)


def require_http_methods(methods):
    """替代 django 原生 require_http_methods，405 时返回 JSON 而非 HTML。"""

    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                return _error_response(
                    "METHOD_NOT_ALLOWED",
                    f"method {request.method} not allowed",
                    {"allowed_methods": list(methods)},
                    405,
                )
            return func(request, *args, **kwargs)

        return wrapper

    return decorator


def api_view(func):
    """统一处理 JSON 解析与 ServiceError 转换。"""

    @csrf_exempt
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        payload = {}
        if request.method in ("POST", "PUT", "PATCH") and request.body:
            try:
                payload = json.loads(request.body.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return _error_response(
                    "INVALID_JSON", "request body is not valid json", {}, 400
                )
            if not isinstance(payload, dict):
                return _error_response(
                    "INVALID_JSON", "request body must be a json object", {}, 400
                )
        try:
            result = func(request, payload, *args, **kwargs)
        except services.ServiceError as exc:
            return _error_response(
                exc.error_code, exc.message, exc.details, exc.http_status
            )
        # 内层装饰器（如 405）可能直接返回响应对象
        if isinstance(result, JsonResponse):
            return result
        data, status = result
        return JsonResponse(data, status=status)

    return wrapper


def _material_to_dict(material):
    return {
        "material_id": material.id,
        "material_code": material.material_code,
        "title": material.title,
        "target_role": material.target_role,
        "maintainer_name": material.maintainer_name,
        "business_line": material.business_line,
        "archived": material.archived,
    }


def _version_to_dict(version, review_status=None):
    data = {
        "version_id": version.id,
        "material_id": version.material_id,
        "version_no": version.version_no,
        "summary": version.summary,
        "change_note": version.change_note,
        "flow_status": version.flow_status,
        "created_at": version.created_at.isoformat(),
    }
    if review_status is not None:
        data["review_status"] = review_status
    return data


def _comment_to_dict(comment):
    return {
        "comment_id": comment.id,
        "version_id": comment.version_id,
        "reviewer_name": comment.reviewer_name,
        "reviewer_role": comment.reviewer_role,
        "comment_text": comment.comment_text,
        "decision": comment.decision,
        "submitted_at": comment.submitted_at.isoformat(),
    }


def _publish_record_to_dict(record):
    return {
        "publish_record_id": record.id,
        "version_id": record.version_id,
        "version_no": record.version.version_no,
        "published_at": record.published_at.isoformat(),
        "publish_scope": record.publish_scope,
        "publish_note": record.publish_note,
        "active": record.active,
    }


def _withdraw_record_to_dict(record):
    return {
        "withdraw_record_id": record.id,
        "version_id": record.version_id,
        "withdrawn_at": record.withdrawn_at.isoformat(),
        "withdraw_reason": record.withdraw_reason,
        "operator_name": record.operator_name,
    }


@api_view
@require_http_methods(["POST"])
def create_material(request, payload):
    material = services.create_material(payload)
    return {"material": _material_to_dict(material)}, 201


@api_view
@require_http_methods(["POST"])
def archive_material(request, payload, material_id):
    material = services.archive_material(material_id)
    return {"material": _material_to_dict(material)}, 200


@api_view
@require_http_methods(["POST"])
def create_version(request, payload, material_id):
    version = services.create_version(material_id, payload)
    return {"version": _version_to_dict(version)}, 201


@api_view
@require_http_methods(["GET"])
def list_version_history(request, payload, material_id):
    versions = services.list_version_history(material_id)
    return {
        "material_id": material_id,
        "versions": [
            _version_to_dict(v, review_status=v.review_status) for v in versions
        ],
    }, 200


@api_view
@require_http_methods(["GET"])
def get_current_publication(request, payload, material_id):
    record = services.get_current_publication(material_id)
    return {
        "material": _material_to_dict(record.version.material),
        "version": _version_to_dict(
            record.version, review_status=record.review_status
        ),
        "publication": _publish_record_to_dict(record),
        "review_status": record.review_status,
    }, 200


@api_view
@require_http_methods(["GET"])
def list_publication_history(request, payload, material_id):
    records = services.list_publication_history(material_id)
    return {
        "material_id": material_id,
        "publications": [_publish_record_to_dict(r) for r in records],
    }, 200


@api_view
@require_http_methods(["POST"])
def submit_for_review(request, payload, version_id):
    version = services.submit_for_review(version_id)
    return {"version": _version_to_dict(version)}, 200


@api_view
@require_http_methods(["POST"])
def add_comment(request, payload, version_id):
    comment, version = services.add_comment(version_id, payload)
    return {
        "comment": _comment_to_dict(comment),
        "version": _version_to_dict(version),
    }, 201


@api_view
@require_http_methods(["POST"])
def approve_version(request, payload, version_id):
    version = services.approve_version(version_id)
    return {"version": _version_to_dict(version)}, 200


@api_view
@require_http_methods(["POST"])
def reject_version(request, payload, version_id):
    version = services.reject_version(version_id, payload)
    return {"version": _version_to_dict(version)}, 200


@api_view
@require_http_methods(["POST"])
def publish_version(request, payload, version_id):
    version, record = services.publish_version(version_id, payload)
    return {
        "version": _version_to_dict(version),
        "publication": _publish_record_to_dict(record),
    }, 200


@api_view
@require_http_methods(["POST"])
def withdraw_version(request, payload, version_id):
    version, record = services.withdraw_version(version_id, payload)
    return {
        "version": _version_to_dict(version),
        "withdraw_record": _withdraw_record_to_dict(record),
    }, 200


@api_view
@require_http_methods(["GET"])
def pending_review_stats(request, payload):
    items = services.count_pending_reviews_by_business_line()
    return {"stats": items}, 200


@api_view
@require_http_methods(["GET"])
def business_line_stats(request, payload):
    items = services.stats_by_business_line()
    for item in items:
        if item["last_published_at"] is not None:
            item["last_published_at"] = item["last_published_at"].isoformat()
    return {"stats": items}, 200


@api_view
@require_http_methods(["GET"])
def consistency_check(request, payload):
    return services.run_consistency_checks(), 200
