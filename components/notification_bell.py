"""
DoseWeave AI - Global Header Notification Bell Component
Displays live unread count from SQLite, dropdown popover with recent notifications,
read/unread management, quick dose actions, and link to the full Notification Center.
Uses periodic fragment polling (not real-time server push).
"""

import datetime
import streamlit as st
from database.database import (
    get_unread_notification_count,
    get_user_in_app_notifications,
    mark_in_app_notification_read,
    mark_all_in_app_notifications_read,
    delete_in_app_notification,
    get_patient_by_user,
)
from services.reminder_service import reminder_service
from utils.ui_feedback import fragment_rerun

CATEGORY_ICONS = {
    "medication_reminder": "💊",
    "clinical_alert": "🚨",
    "schedule_update": "📅",
    "health_assessment": "🩺",
    "account": "🔐",
}

PRIORITY_COLORS = {
    "critical": "#DC2626",
    "high": "#D97706",
    "standard": "#2563EB",
    "low": "#64748B",
}


def format_relative_time(ts_str: str) -> str:
    if not ts_str:
        return ""
    try:
        s = str(ts_str).replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        diff = datetime.datetime.now(datetime.timezone.utc) - dt
        secs = max(0, int(diff.total_seconds()))
        if secs < 60:
            return "just now"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        return f"{secs // 86400}d ago"
    except Exception:
        return str(ts_str)[:16]


def _render_bell_inner(user_id: int):
    unread = get_unread_notification_count(user_id)
    label = f"🔔 {unread}" if unread > 0 else "🔔"

    with st.popover(label, use_container_width=True):
        hc1, hc2 = st.columns([2, 1.3])
        with hc1:
            st.markdown(f"**Notifications** ({unread} unread)")
        with hc2:
            if unread > 0 and st.button("Mark all read", key="bell_mark_all_read", use_container_width=True):
                mark_all_in_app_notifications_read(user_id)
                fragment_rerun()

        recent = get_user_in_app_notifications(user_id, filter_mode="all", limit=6, offset=0)
        needs_patient = any(
            item.get("related_dose_id") and item.get("dose_status") in ("scheduled", "snoozed")
            for item in recent
        )
        patient = get_patient_by_user(user_id) if needs_patient else None
        patient_id = patient["id"] if patient else None
        if not recent:
            st.info("No notifications yet. Reminders and clinical alerts will appear here.")
        else:
            for item in recent:
                nid = item["id"]
                is_unread = not bool(item.get("is_read"))
                icon = CATEGORY_ICONS.get(item.get("category", ""), "🔔")
                pri = item.get("priority", "standard")
                pri_color = PRIORITY_COLORS.get(pri, "#2563EB")
                rel_t = format_relative_time(item.get("created_at", ""))
                dot = "🔵 " if is_unread else ""

                with st.container(border=True):
                    st.markdown(
                        f"{dot}{icon} **{item.get('title', 'Notification')}** "
                        f"<span style='color:{pri_color};font-size:0.72rem;font-weight:700;'>[{pri.upper()}]</span> "
                        f"<span style='color:#64748B;font-size:0.74rem;'>• {rel_t}</span>",
                        unsafe_allow_html=True,
                    )
                    st.caption(item.get("message", ""))

                    b_cols = st.columns([1, 1, 1, 0.9])
                    with b_cols[0]:
                        if is_unread:
                            if st.button("Mark read", key=f"bell_read_{nid}", use_container_width=True):
                                mark_in_app_notification_read(nid, user_id, is_read=True)
                                fragment_rerun()
                        else:
                            if st.button("Mark unread", key=f"bell_unread_{nid}", use_container_width=True):
                                mark_in_app_notification_read(nid, user_id, is_read=False)
                                fragment_rerun()
                    with b_cols[1]:
                        if item.get("action_page"):
                            if st.button(item.get("action_label") or "Open", key=f"bell_nav_{nid}", use_container_width=True):
                                mark_in_app_notification_read(nid, user_id, is_read=True)
                                st.session_state.current_page = item["action_page"]
                                st.rerun()
                    with b_cols[2]:
                        dose_id = item.get("related_dose_id")
                        if dose_id and item.get("dose_status") in ("scheduled", "snoozed") and patient_id:
                            if st.button("✓ Taken", key=f"bell_take_{nid}", use_container_width=True, type="primary"):
                                reminder_service.mark_dose_taken(dose_id, user_id=user_id, patient_id=patient_id)
                                mark_in_app_notification_read(nid, user_id, is_read=True)
                                st.session_state.patient_dirty = True
                                if hasattr(st, "toast"):
                                    st.toast("Dose marked as Taken ✓", icon="✅")
                                fragment_rerun()
                    with b_cols[3]:
                        if st.button("🗑️ Delete", key=f"bell_del_{nid}", use_container_width=True):
                            delete_in_app_notification(nid, user_id)
                            fragment_rerun()

        st.divider()
        if st.button("View All Notifications →", key="bell_view_all", type="primary", use_container_width=True):
            st.session_state.current_page = "notifications"
            st.rerun()


def render_notification_bell(user_id: int):
    if hasattr(st, "fragment"):
        @st.fragment(run_every="60s")
        def _polled_bell():
            _render_bell_inner(user_id)
        _polled_bell()
    else:
        _render_bell_inner(user_id)
