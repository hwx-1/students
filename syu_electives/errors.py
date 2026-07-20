class SyuError(Exception):
    """工具可预期错误的基类。"""


class ConfigurationError(SyuError):
    """配置缺失或不合法。"""


class AuthenticationError(SyuError):
    """登录失败。"""


class SessionExpired(SyuError):
    """登录会话已失效。"""


class ApiError(SyuError):
    """教务系统返回了无法处理的响应。"""


class CaptchaError(SyuError):
    """验证码识别或验证失败。"""

