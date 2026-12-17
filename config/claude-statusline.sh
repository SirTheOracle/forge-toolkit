#!/bin/bash
exec python3 -c '
import json
import math
import re
import sys

try:
    payload = json.load(sys.stdin)
    model = payload["model"]["display_name"]
    if not isinstance(model, str) or not re.fullmatch(r"[^\[\]\r\n\x00-\x1f]+", model):
        raise ValueError("invalid model")
except (ValueError, TypeError, KeyError):
    model, payload = "Claude", {}

value = "--"
window = payload.get("context_window")
if isinstance(window, dict):
    tokens = window.get("total_input_tokens")
    pct = window.get("used_percentage")
    if type(tokens) is int and tokens >= 0:
        if tokens == 0 and (pct is None or (type(pct) in (int, float) and pct == 0)):
            value = "0k (0%)"
        elif tokens > 0 and type(pct) in (int, float) and math.isfinite(pct) and 0 <= pct <= 100:
            value = f"{max(1, (tokens + 500) // 1000)}k ({max(1, math.ceil(pct))}%)"
print(f"[{model}] ctx: {value}")
'
