from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Unified commercial API error carrying machine-readable code & HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def unauthorized(message: str = "未登录或登录态已失效") -> AppError:
    return AppError("UNAUTHORIZED", message, status_code=401)


def forbidden(message: str = "无权限执行该操作") -> AppError:
    return AppError("FORBIDDEN", message, status_code=403)


def not_found(message: str = "资源不存在") -> AppError:
    return AppError("NOT_FOUND", message, status_code=404)


def conflict(code: str = "CONFLICT_REVISION", message: str = "版本冲突，请刷新后重试") -> AppError:
    return AppError(code, message, status_code=409)


def insufficient_stardust(available: float, required: float) -> AppError:
    return AppError(
        "INSUFFICIENT_STARDUST",
        f"星尘余额不足，当前可用 {available:.2f}，需冻结 {required:.2f}",
        status_code=402,
        details={"available": round(available, 4), "required": round(required, 4)},
    )
