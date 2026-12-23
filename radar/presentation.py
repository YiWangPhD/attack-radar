"""Diagnostic labels and formatting only."""
LABELS = {
    "zh": ("秒", "状态", "可见", "其他", "有效功率", "本人功率", "对齐误差", "瓦", "毫秒"),
    "en": ("s", "state", "visible", "peers", "valid", "self", "error", "W", "ms"),
}
STATES = dict(ok="正常", degraded="覆盖不全", paused="暂停", gap="缺片",
              expired="过期", disconnected="断开")


def line(obs, language):
    state = obs["state"]
    if language == "zh":
        state = STATES[state]
    def show(value):
        return "--" if value is None else str(value)
    return "  ".join(map(show, [state, obs["visible_count"], obs["peer_count"],
                                obs["power_valid_count"], (obs["self"] or {}).get("power_w"),
                                obs["alignment_error_ms"]]))
