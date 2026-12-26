from rest_framework.exceptions import APIException


class Problem(APIException):
    def __init__(self, status, code, message):
        self.status_code = status
        self.code = code
        super().__init__(message)


def fail(status, code, message):
    raise Problem(status, code, message)


def exception_handler(exc, context):
    from rest_framework.views import exception_handler as drf_handler
    response = drf_handler(exc, context)
    if response is None:
        return None
    code = getattr(exc, "code", None)
    if not isinstance(code, str):
        code = {400: "validation_error", 401: "unauthorized", 403: "forbidden",
                404: "not_found", 405: "method_not_allowed", 429: "rate_limited"}.get(response.status_code, "error")
    message = str(exc.detail) if isinstance(exc, Problem) else "Request could not be processed"
    details = None if isinstance(exc, Problem) else response.data
    response.data = {"error": {"code": code, "message": message, "details": details}}
    return response
