"""视图层：解析 JSON 请求、调用服务层、组装统一 JSON 响应。

所有响应均为 JSON；错误响应固定为
    {"error_code": "...", "message": "...", "details": {...}}
"""
import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import services
from .exceptions import ServiceError


def _error_response(error_code, message, http_status, details=None):
    return JsonResponse(
        {"error_code": error_code, "message": message, "details": details or {}},
        status=http_status,
    )


def _parse_json(request):
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ServiceError("INVALID_JSON", "请求体不是合法的 JSON", http_status=400)
    if not isinstance(data, dict):
        raise ServiceError("INVALID_JSON", "请求体必须是 JSON 对象", http_status=400)
    return data


def _method(request, allowed):
    """校验 HTTP 方法，返回 None 表示通过，否则返回 405 响应。"""
    if request.method not in allowed:
        return _error_response(
            "METHOD_NOT_ALLOWED",
            f"仅支持 {', '.join(allowed)}",
            405,
            details={"method": request.method},
        )
    return None


def _handle(func):
    """统一捕获 ServiceError 并转为标准错误响应。"""
    try:
        return func()
    except ServiceError as exc:
        return _error_response(
            exc.error_code, exc.message, exc.http_status, exc.details
        )


# --------------------------------------------------------------------------- #
# 材料
# --------------------------------------------------------------------------- #
@csrf_exempt
def materials_collection(request):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    data = None
    try:
        data = _parse_json(request)
    except ServiceError as exc:
        return _error_response(exc.error_code, exc.message, exc.http_status, exc.details)
    return _handle(lambda: JsonResponse(services.create_material(data), status=201))


@csrf_exempt
def archive_material(request, material_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    return _handle(
        lambda: JsonResponse(services.archive_material(material_id), status=200)
    )


# --------------------------------------------------------------------------- #
# 版本
# --------------------------------------------------------------------------- #
@csrf_exempt
def versions_collection(request, material_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    try:
        data = _parse_json(request)
    except ServiceError as exc:
        return _error_response(exc.error_code, exc.message, exc.http_status, exc.details)
    return _handle(
        lambda: JsonResponse(services.add_version(material_id, data), status=201)
    )


@csrf_exempt
def submit_version(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.submit_version(version_id)))


@csrf_exempt
def approve_version(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.approve_version(version_id)))


@csrf_exempt
def reject_version(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.reject_version(version_id)))


@csrf_exempt
def comments_collection(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    try:
        data = _parse_json(request)
    except ServiceError as exc:
        return _error_response(exc.error_code, exc.message, exc.http_status, exc.details)
    return _handle(
        lambda: JsonResponse(services.add_comment(version_id, data), status=201)
    )


@csrf_exempt
def publish_version(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    try:
        data = _parse_json(request)
    except ServiceError as exc:
        return _error_response(exc.error_code, exc.message, exc.http_status, exc.details)
    return _handle(
        lambda: JsonResponse(services.publish_version(version_id, data), status=201)
    )


@csrf_exempt
def withdraw_version(request, version_id):
    guard = _method(request, ["POST"])
    if guard:
        return guard
    try:
        data = _parse_json(request)
    except ServiceError as exc:
        return _error_response(exc.error_code, exc.message, exc.http_status, exc.details)
    return _handle(
        lambda: JsonResponse(services.withdraw_version(version_id, data))
    )


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
@csrf_exempt
def version_history(request, material_id):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.get_version_history(material_id)))


@csrf_exempt
def current_publication(request, material_id):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.get_current_publication(material_id)))


@csrf_exempt
def publication_history(request, material_id):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.list_publication_history(material_id)))


@csrf_exempt
def stats_pending_by_business_line(request):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.stats_pending_by_business_line()))


@csrf_exempt
def stats_business_lines(request):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.stats_business_lines()))


@csrf_exempt
def consistency_check(request):
    guard = _method(request, ["GET"])
    if guard:
        return guard
    return _handle(lambda: JsonResponse(services.consistency_check()))


# --------------------------------------------------------------------------- #
# 全局错误处理
# --------------------------------------------------------------------------- #
def handler404(request, exception=None):
    return _error_response("NOT_FOUND", "资源不存在", 404)


def handler500(request):
    return _error_response("INTERNAL_ERROR", "服务器内部错误", 500)
