"""
DoseWeave AI - Instant Action Feedback & Toast Notifications
Persists action confirmations across Streamlit full or fragment reruns and renders
both a floating toast (visible regardless of scroll position) and an inline alert
right beside the form or control the user interacted with.
"""

from typing import Dict, List
import streamlit as st

_FEEDBACK_KEY = "_dw_feedback_queue"


def flash_feedback(
    message: str,
    level: str = "success",
    icon: str = "✅",
    scope_key: str = "global",
) -> None:
    """Queue a feedback message to survive `st.rerun()` and render at `scope_key`."""
    queue: Dict[str, List[Dict[str, str]]] = st.session_state.setdefault(_FEEDBACK_KEY, {})
    bucket = queue.setdefault(scope_key, [])
    bucket.append(
        {
            "message": str(message),
            "level": level,
            "icon": icon,
        }
    )


def consume_feedback(
    scope_key: str = "global",
    inline: bool = True,
    toast: bool = True,
) -> None:
    """Pop and display all queued feedback messages for `scope_key`."""
    queue: Dict[str, List[Dict[str, str]]] = st.session_state.get(_FEEDBACK_KEY) or {}
    items = queue.pop(scope_key, None) or []
    for item in items:
        msg = item.get("message", "")
        lvl = item.get("level", "success")
        ico = item.get("icon", "✅")
        if not msg:
            continue
        if toast and hasattr(st, "toast"):
            try:
                st.toast(msg, icon=ico)
            except Exception:
                pass
        if inline:
            if lvl == "error":
                st.error(msg)
            elif lvl == "warning":
                st.warning(msg)
            elif lvl == "info":
                st.info(msg)
            else:
                st.success(msg)


def fragment_rerun() -> None:
    """Re-runs only the active `@st.fragment` when possible, safely falling back to full rerun."""
    if hasattr(st, "fragment"):
        try:
            st.rerun(scope="fragment")
            return
        except Exception:
            pass
    st.rerun()
