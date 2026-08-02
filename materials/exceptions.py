"""业务异常，携带统一错误响应所需的字段。"""


class ServiceError(Exception):
    """服务层业务异常。

    error_code / message / details 与统一错误响应结构一一对应，
    http_status 用于视图层设置响应码。
    """

    def __init__(self, error_code, message, http_status=400, details=None):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


class NotFoundError(ServiceError):
    def __init__(self, message, details=None):
        super().__init__("NOT_FOUND", message, http_status=404, details=details)


class ValidationError(ServiceError):
    def __init__(self, message, details=None):
        super().__init__("VALIDATION_ERROR", message, http_status=400, details=details)


class ConflictError(ServiceError):
    def __init__(self, error_code, message, details=None):
        super().__init__(error_code, message, http_status=409, details=details)
