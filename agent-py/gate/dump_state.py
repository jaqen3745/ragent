"""打印验证会话存下来的消息，排查用。用法：python gate/dump_state.py 会话ID关键字"""

import sys

import psycopg

from ragent_agent.chat.state import parse_state
from ragent_agent.config import load_settings

with psycopg.connect(**load_settings().pg_params) as conn:
    rows = conn.execute(
        "SELECT session_id, payload FROM t_agent_state WHERE user_id = 'gate-user' AND session_id LIKE %s"
        " ORDER BY session_id", (f"%{sys.argv[1]}%",)
    ).fetchall()
for session_id, payload in rows:
    state = parse_state(payload)
    print(f"== {session_id} 待确认={state.pending}")
    for message in state.messages:
        model = getattr(message, "model_name", "") or ""
        for part in message.parts:
            text = getattr(part, "content", None) or getattr(part, "args", "")
            extra = getattr(part, "tool_call_id", "") or ""
            print(f"  {message.state:<12}{part.part_kind:<13}{getattr(part, 'tool_name', '') or ''} "
                  f"{getattr(part, 'outcome', '')} {extra[-8:]} {str(text)[:110]!r} {model}")
