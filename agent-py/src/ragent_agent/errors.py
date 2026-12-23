"""错误码和 Java 的 BaseErrorCode 一致。"""

CLIENT_ERROR = "A000001"
SERVICE_ERROR = "B000001"
SERVICE_ERROR_MESSAGE = "系统执行出错"


class AppError(Exception):
    """可以把 message 直接展示给用户的错误。"""

    code = SERVICE_ERROR

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ClientError(AppError):
    code = CLIENT_ERROR


class ServiceError(AppError):
    code = SERVICE_ERROR
