"""One main completion. Author markup and variables stay on the ST path."""
from app.modules.memory.parser import ParsedTurnOutput
from app.modules.preflight.engine import PreflightResult


def parse_lite(raw):
    # Do not interpret arbitrary author labels as platform state or character names.
    return ParsedTurnOutput(raw_content=raw, narrative_text=raw, state_block_raw=None)


def instructions(level, checks):
    if level == "off":
        return PreflightResult(phase="off", mode="off", memo=None)
    rules = [
        "按作者的文风与输出格式续写，不替玩家做决定。根据原文判断在场、私聊和各人实际所知，"
        "推测不当成事实，分别获知不等于互相知情，公开结果不等于公开来源。"
        "沿用上次状态，核对实际增减、余额和累计次数，假设与取消不扣费。正文和作者各栏保持一致。"
    ]
    ids = ["lite_basic"]
    if level == "strict":
        rules.append("写完前再核对一次角色出入场、发言依据与数值，按作者要求补齐标签，不输出检查过程。")
        ids.append("lite_review")
    conditions = {
        "multi_character": "多人场景", "has_private_secrets": "涉及私密信息",
        "has_l1": "已有状态", "has_due_threads": "有到期伏笔", "intimate_or_push": "亲密或推进情节",
    }
    for i, check in enumerate(checks or []):
        rule = str(check.get("rule") or "").strip()
        if not rule:
            continue
        trigger = check.get("trigger") or "always"
        # Let the main model evaluate conditions, without a second inference.
        if trigger != "always":
            rule = f"仅当满足条件「{conditions.get(trigger, trigger)}」时：{rule}"
        ids.append(str(check.get("id") or f"custom_{i}"))
        rules.append(rule)
    return PreflightResult(phase="rule_only", mode="lite_" + level, memo=None,
                           rules=list(dict.fromkeys(rules)), triggered_check_ids=ids)
