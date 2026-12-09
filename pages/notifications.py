"""
DoseWeave AI - Notification Center Page
Full persistent notification history with category/date/read filters, search,
read/unread management, archiving (without deleting clinical/adherence records),
pagination, and direct dose/navigation actions.
"""

import streamlit as st
from database.database import (
    get_user_in_app_notifications,
    get_unread_notification_count,
    mark_in_app_notification_read,
    mark_all_in_app_notifications_read,
    archive_in_app_notification,
    delete_in_app_notification,
    get_patient_by_user,
)
from components.header import render_header
from components.notification_bell import CATEGORY_ICONS, PRIORITY_COLORS, format_relative_time
from services.reminder_service import reminder_service
from utils.ui_feedback import flash_feedback, consume_feedback, fragment_rerun


def render_notifications_page():
    user = st.session_state.get("user")
    if not user:
        st.warning("Please log in to view your notifications.")
        return

    user_id = user["user_id"]
    patient = get_patient_by_user(user_id)
    patient_id = patient["id"] if patient else None

    render_header(
        title="NOTIFICATION CENTER",
        subtitle="Medication reminders, clinical safety alerts, schedule updates, and account notifications",
        breadcrumb="DoseWeave",
    )

    def _notifications_center_body():
        consume_feedback(scope_key="notif_center", inline=True, toast=True)
        unread = get_unread_notification_count(user_id)

        top1, top2, top3 = st.columns([2, 1, 1])
        with top1:
            st.markdown(f"**Unread Notifications:** `{unread}` &nbsp;|&nbsp; *Auto-refreshes via periodic polling*")
        with top2:
            if unread > 0 and st.button("✓ Mark All as Read", key="nc_mark_all", use_container_width=True, type="primary"):
                mark_all_in_app_notifications_read(user_id)
                flash_feedback("All notifications marked as read.", icon="✅", scope_key="notif_center")
                fragment_rerun()
        with top3:
            if st.button("⚙️ Notification Settings", key="nc_to_settings", use_container_width=True):
                st.session_state.current_page = "profile"
                st.rerun()

        # Filters
        f1, f2, f3, f4 = st.columns([1.1, 1.3, 1.4, 1.2])
        with f1:
            filter_mode = st.selectbox(
                "Status",
                options=["all", "unread", "archived"],
                format_func=lambda x: {"all": "Active (All)", "unread": "Unread Only", "archived": "Archived"}[x],
                key="nc_status_filter",
            )
        with f2:
            cat_filter = st.selectbox(
                "Category",
                options=["all", "medication_reminder", "clinical_alert", "schedule_update", "health_assessment", "account"],
                format_func=lambda x: {
                    "all": "All Categories",
                    "medication_reminder": "💊 Medication Reminders",
                    "clinical_alert": "🚨 Clinical Alerts",
                    "schedule_update": "📅 Schedule Updates",
                    "health_assessment": "🩺 Health Assessments",
                    "account": "🔐 Account Notifications",
                }[x],
                key="nc_cat_filter",
            )
        with f3:
            search_q = st.text_input("Search", placeholder="Search title, message, or medicine...", key="nc_search")
        with f4:
            use_date = st.checkbox("Filter by date", key="nc_use_date")
            date_from = date_to = None
            if use_date:
                d_val = st.date_input("Date", key="nc_date_val")
                date_from = date_to = d_val.isoformat()

        page_size = st.session_state.get("nc_limit", 20)
        items = get_user_in_app_notifications(
            user_id=user_id,
            filter_mode=filter_mode,
            category=cat_filter,
            search_query=search_q,
            date_from=date_from,
            date_to=date_to,
            limit=page_size,
            offset=0,
        )

        if not items:
            st.info("No notifications match the selected filters.")
            return

        for item in items:
            nid = item["id"]
            is_unread = not bool(item.get("is_read"))
            icon = CATEGORY_ICONS.get(item.get("category", ""), "🔔")
            pri = item.get("priority", "standard")
            pri_color = PRIORITY_COLORS.get(pri, "#2563EB")
            rel_t = format_relative_time(item.get("created_at", ""))
            status_label = "UNREAD" if is_unread else "READ"

            with st.container(border=True):
                c_main, c_meta = st.columns([3.5, 1.5])
                with c_main:
                    st.markdown(
                        f"{'🔵 ' if is_unread else ''}{icon} **{item.get('title', '')}** "
                        f"&nbsp;<span style='color:{pri_color};font-size:0.75rem;font-weight:700;'>[{pri.upper()}]</span>",
                        unsafe_allow_html=True,
                    )
                    st.write(item.get("message", ""))
                    meta_parts = [f"Category: `{item.get('category')}`", f"Status: `{status_label}`", f"Created: {item.get('created_at', '')[:19]} ({rel_t})"]
                    if item.get("medicine_name"):
                        meta_parts.append(f"Medication: **{item['medicine_name']}** ({item.get('dose_amount', '')} at {item.get('scheduled_time', '')})")
                    st.caption(" | ".join(meta_parts))

                with c_meta:
                    if is_unread:
                        if st.button("Mark Read", key=f"nc_read_{nid}", use_container_width=True):
                            mark_in_app_notification_read(nid, user_id, is_read=True)
                            fragment_rerun()
                    else:
                        if st.button("Mark Unread", key=f"nc_unread_{nid}", use_container_width=True):
                            mark_in_app_notification_read(nid, user_id, is_read=False)
                            fragment_rerun()

                    if item.get("action_page"):
                        if st.button(item.get("action_label") or "Open Section", key=f"nc_open_{nid}", use_container_width=True):
                            mark_in_app_notification_read(nid, user_id, is_read=True)
                            st.session_state.current_page = item["action_page"]
                            st.rerun()

                    if not item.get("is_archived"):
                        if st.button("Archive", key=f"nc_arch_{nid}", use_container_width=True):
                            archive_in_app_notification(nid, user_id)
                            flash_feedback("Notification archived.", level="info", icon="📦", scope_key="notif_center")
                            fragment_rerun()

                    if st.button("🗑️ Delete", key=f"nc_del_{nid}", use_container_width=True):
                        delete_in_app_notification(nid, user_id)
                        flash_feedback("Notification removed.", level="info", icon="🗑️", scope_key="notif_center")
                        fragment_rerun()

                dose_id = item.get("related_dose_id")
                if dose_id and item.get("dose_status") in ("scheduled", "snoozed") and patient_id:
                    dc1, dc2, dc3 = st.columns(3)
                    with dc1:
                        if st.button("✓ Mark Taken", key=f"nc_take_{nid}", use_container_width=True, type="primary"):
                            reminder_service.mark_dose_taken(dose_id, user_id=user_id, patient_id=patient_id)
                            mark_in_app_notification_read(nid, user_id, is_read=True)
                            st.session_state.patient_dirty = True
                            flash_feedback("Dose marked as Taken ✓", icon="✅", scope_key="notif_center")
                            fragment_rerun()
                    with dc2:
                        if st.button("⏸️ Snooze 15m", key=f"nc_snooze_{nid}", use_container_width=True):
                            reminder_service.snooze_dose(dose_id, minutes=15, user_id=user_id, patient_id=patient_id)
                            st.session_state.patient_dirty = True
                            flash_feedback("Dose snoozed for 15 minutes ⏸️", level="info", icon="⏸️", scope_key="notif_center")
                            fragment_rerun()
                    with dc3:
                        if st.button("✕ Mark Missed", key=f"nc_miss_{nid}", use_container_width=True):
                            reminder_service.mark_dose_missed(dose_id, user_id=user_id, patient_id=patient_id)
                            mark_in_app_notification_read(nid, user_id, is_read=True)
                            st.session_state.patient_dirty = True
                            flash_feedback("Dose marked as Missed.", level="warning", icon="⚠️", scope_key="notif_center")
                            fragment_rerun()

        if len(items) >= page_size:
            if st.button("Load More Notifications", key="nc_load_more", use_container_width=True):
                st.session_state.nc_limit = page_size + 20
                fragment_rerun()

    if hasattr(st, "fragment"):
        st.fragment(_notifications_center_body)()
    else:
        _notifications_center_body()
