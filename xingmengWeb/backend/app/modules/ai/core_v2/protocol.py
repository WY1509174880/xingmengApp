"""Opt-in generation protocol, pinned to a single trial session."""

from app.config import get_settings
from app.shared.errors import AppError


def is_trial(sess):
    return (sess.opening_payload_json or {}).get("_xm_core_v2") == str(sess.id)


def require_write_access(sess, request):
    if is_trial(sess) and (not get_settings().core_v2_trials or request.headers.get("X-XM-Core") != "2"):
        raise AppError("CORE_PROTOCOL", "试演档当前只读，请确认版本与试演开关", 409)


def generation_version(sess, request):
    trial = is_trial(sess)
    protocol = request.core_protocol if request else 1
    if protocol != (2 if trial else 1) or (trial and not get_settings().core_v2_trials):
        raise AppError("CORE_PROTOCOL", "试演已关闭或版本不一致，请刷新或打开原存档", 409)
    return trial
