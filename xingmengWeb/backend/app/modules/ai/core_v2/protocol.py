"""Opt-in generation protocol, pinned to a single trial session."""

from app.config import get_settings
from app.shared.errors import AppError


def is_trial(sess):
    return (sess.opening_payload_json or {}).get("_xm_core_v2") == str(sess.id)


def is_lite(sess):
    return is_trial(sess) and sess.opening_payload_json.get("_xm_core_lite") == str(sess.id)


def is_story_v3(sess):
    return (sess.opening_payload_json or {}).get("_xm_core_v3") == str(sess.id)


def story_v3_managed_delta(sess) -> bool:
    return bool(is_story_v3(sess) and (sess.opening_payload_json or {}).get("_xm_v3_managed_delta"))


def trial_info(sess):
    if is_story_v3(sess):
        return {
            "core_v3_trial": True,
            "managed_memory_delta": story_v3_managed_delta(sess),
        }
    if is_lite(sess):
        return {"core_v2_trial": True, "core_lite_trial": True}
    return {"core_v2_trial": True} if is_trial(sess) else {}


def require_write_access(sess, request):
    if is_trial(sess) and (not get_settings().core_v2_trials or request.headers.get("X-XM-Core") != "2"):
        raise AppError("CORE_PROTOCOL", "试演档当前只读，请确认版本与试演开关", 409)


def generation_version(sess, request):
    if is_story_v3(sess):
        protocol = request.core_protocol if request else 4
        if protocol != 4:
            raise AppError("CORE_PROTOCOL", "故事 V3 存档请使用 core_protocol=4", 409)
        return False
    if is_lite(sess) and getattr(sess,"view_mode",None) == "theater" and not get_settings().lite_stage_trials:
        raise AppError("CORE_PROTOCOL", "剧场试演已关闭", 409)
    trial = is_trial(sess)
    protocol = request.core_protocol if request else 1
    if protocol != (3 if is_lite(sess) else 2 if trial else 1) or (trial and not get_settings().core_v2_trials):
        raise AppError("CORE_PROTOCOL", "试演已关闭或版本不一致，请刷新或打开原存档", 409)
    return trial
