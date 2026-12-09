"""
DoseWeave - Nearby Healthcare Locations (Step 4)
Embeds the DoseWeave Healthcare Maps application (/embed route) seamlessly inside
the clinical workflow with exact-origin postMessage synchronization, responsive layout,
geolocation & fullscreen permissions, emergency triage context, and resilient SOS 112 fallback.
"""

from __future__ import annotations

import json
import streamlit as st
import streamlit.components.v1 as components

from components.header import render_header
from database.database import (
    get_assessment_history,
    get_patient_by_user,
    get_patient_symptoms,
)
from services.emergency_service import emergency_service
from services.hospital_service import (
    build_embed_url,
    build_initial_context_message,
    build_standalone_url,
    ensure_maps_server_running,
    get_app_base_url,
    get_maps_base_url,
)


def _render_clean_html(html_str: str) -> None:
    """Renders HTML cleanly without CommonMark indentation bugs."""
    if hasattr(st, "html"):
        st.html(html_str)
    else:
        cleaned = "\n".join(line.strip() for line in html_str.strip().split("\n"))
        st.markdown(cleaned, unsafe_allow_html=True)


def _evaluate_emergency_context(user_id: int | None) -> tuple[bool, list[str]]:
    """Checks non-sensitive high-risk / emergency triage flags for UI mode selection."""
    patient = st.session_state.get("current_patient")
    if (patient is None or st.session_state.get("patient_dirty", False)) and user_id:
        patient = get_patient_by_user(user_id)
        st.session_state.current_patient = patient

    patient_id = patient["id"] if patient else st.session_state.get("current_patient_id")

    history = st.session_state.get("assessment_history")
    if (history is None or st.session_state.get("assessment_dirty", False)) and patient_id:
        history = get_assessment_history(patient_id)
        st.session_state.assessment_history = history
        st.session_state.assessment_dirty = False
    history = history or []

    latest_assessment = history[0] if history else st.session_state.get("last_prediction")

    is_high_risk = False
    if latest_assessment:
        risk_level_str = str(latest_assessment.get("risk_level", "")).upper()
        if (
            "HIGH" in risk_level_str
            or latest_assessment.get("emergency_flag") == 1
            or latest_assessment.get("is_emergency")
        ):
            is_high_risk = True

    flagged_symptoms: list[str] = []
    if patient_id:
        symptoms = get_patient_symptoms(patient_id) or []
        emerg_eval = emergency_service.evaluate_emergency(symptoms) or {}
        if emerg_eval.get("is_emergency"):
            is_high_risk = True
            flagged_symptoms = list(emerg_eval.get("flagged_symptoms") or [])

    return is_high_risk, flagged_symptoms


def _render_offline_emergency_fallback(status_detail: str) -> None:
    """Displays SOS 112/108/102 assistance and recovery steps if the maps service is offline."""
    st.error(f"DoseWeave Healthcare Maps service is unavailable: {status_detail}")
    _render_clean_html("""
<div style="background:#FEF2F2;border:1px solid #FECACA;border-left:5px solid #DC2626;border-radius:12px;padding:1.2rem 1.4rem;margin:0.85rem 0;">
    <div style="font-size:0.78rem;font-weight:800;color:#B91C1C;letter-spacing:0.06em;text-transform:uppercase;">
        EMERGENCY ASSISTANCE (ALWAYS AVAILABLE)
    </div>
    <div style="font-size:1.1rem;font-weight:800;color:#0F172A;margin-top:0.25rem;">
        India National Emergency Helpline: Call 112 (Unified ERSS) · 108 (Ambulance) · 102 (Maternal/Child)
    </div>
    <div style="font-size:0.86rem;color:#475569;margin-top:0.35rem;line-height:1.5;">
        DoseWeave does not dispatch ambulances automatically. In any urgent or life-threatening emergency, dial <strong>112</strong> directly.
    </div>
    <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:0.85rem;">
        <a href="tel:112" style="background:#DC2626;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:0.88rem;padding:0.5rem 1rem;border-radius:8px;display:inline-block;">📞 Call 112 Now</a>
        <a href="tel:108" style="background:#FFFFFF;color:#B91C1C;border:1px solid #FCA5A5;text-decoration:none;font-weight:700;font-size:0.88rem;padding:0.5rem 1rem;border-radius:8px;display:inline-block;">🚑 Call 108 Ambulance</a>
        <a href="tel:102" style="background:#FFFFFF;color:#334155;border:1px solid #CBD5E1;text-decoration:none;font-weight:700;font-size:0.88rem;padding:0.5rem 1rem;border-radius:8px;display:inline-block;">👶 Call 102</a>
    </div>
</div>
""")
    c_retry, _ = st.columns([1.2, 2.8])
    with c_retry:
        if st.button("🔄 Retry Healthcare Maps Connection", key="btn_retry_maps_srv", type="primary", use_container_width=True):
            st.rerun()


def render_nearby_hospitals() -> None:
    user = st.session_state.get("user")
    user_id = user.get("user_id", st.session_state.get("user_id")) if user else st.session_state.get("user_id")

    is_high_risk, flagged_symptoms = _evaluate_emergency_context(user_id)

    render_header(
        title="NEARBY HEALTHCARE LOCATIONS",
        subtitle="Step 4 of 4: Real-time hospital, clinic, pharmacy & emergency facility locator powered by DoseWeave Healthcare Maps",
        breadcrumb="DoseWeave > Process",
        active_step=4,
    )

    if is_high_risk:
        symptoms_note = (
            f" Detected red-flag indicators: {', '.join(flagged_symptoms)}."
            if flagged_symptoms
            else ""
        )
        _render_clean_html(f"""
<div class="emergency-banner" style="margin-bottom: 1.25rem;">
    <div class="emergency-banner-title">⚠️ URGENT MEDICAL EVALUATION RECOMMENDED</div>
    <div class="emergency-banner-text">
        Your clinical risk evaluation indicates urgent medical attention may be required.{symptoms_note}
        The Healthcare Maps locator below has been pre-focused on <strong>Emergency</strong> facilities, and SOS 112 dialing is active.
    </div>
    <div style="margin-top:0.65rem;display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
        <a href="tel:112" style="background:#DC2626;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:0.84rem;padding:0.42rem 0.9rem;border-radius:8px;">📞 Call 112 (Emergency)</a>
        <a href="tel:108" style="background:#FFFFFF;color:#991B1B;border:1px solid #FCA5A5;text-decoration:none;font-weight:700;font-size:0.84rem;padding:0.42rem 0.9rem;border-radius:8px;">🚑 Call 108 (Ambulance)</a>
    </div>
</div>
""")

    # Ensure DoseWeave Healthcare Maps server is ready (auto-starts local Vite server if needed)
    with st.spinner("Connecting to DoseWeave Healthcare Maps..."):
        maps_ready, status_msg = ensure_maps_server_running(timeout_seconds=15.0)

    if not maps_ready:
        _render_offline_emergency_fallback(status_msg)
        return

    maps_origin = get_maps_base_url()
    parent_origin = get_app_base_url()
    default_category = "emergency" if is_high_risk else "all"
    default_radius_km = 10

    # Sync non-sensitive UI toolbar above the embedded maps application
    bar_c1, bar_c2 = st.columns([3.0, 1.3])
    with bar_c1:
        _render_clean_html(f"""
<div style="display:flex;align-items:center;gap:10px;background:#F8FAFC;border:1px solid #E2E8F0;border-left:4px solid #0284C7;border-radius:10px;padding:0.55rem 0.9rem;">
    <span class="pulse-dot" style="background-color:#10B981;"></span>
    <div style="font-size:0.84rem;color:#334155;">
        <strong style="color:#0F172A;">DoseWeave Healthcare Maps Live</strong>
        <span style="margin-left:6px;color:#64748B;">· Real-time OpenStreetMap (Overpass + Nominatim) · GPS, PIN Search &amp; SOS 112 ready</span>
    </div>
</div>
""")
    with bar_c2:
        st.link_button(
            "🗺️ Open Standalone Maps ↗",
            build_standalone_url(maps_origin),
            use_container_width=True,
        )

    embed_url = build_embed_url(
        base_url=maps_origin,
        category=default_category,
        radius_km=default_radius_km,
        theme="light",
        compact=True,
        parent_origin=parent_origin,
    )
    initial_context_msg = build_initial_context_message(
        category=default_category,
        radius_km=default_radius_km,
        theme="light",
    )

    iframe_height = 760
    components.html(
        f"""
        <div style="width:100%;height:{iframe_height - 36}px;border-radius:14px;overflow:hidden;border:1px solid #CBD5E1;background:#FFFFFF;box-shadow:0 4px 16px rgba(15,23,42,0.06);">
          <iframe
            id="doseweave-maps-frame"
            title="DoseWeave Healthcare Maps"
            style="width:100%;height:100%;border:0;display:block;"
            allow="geolocation; fullscreen"
            allowfullscreen
            loading="eager"
            referrerpolicy="strict-origin-when-cross-origin"
          ></iframe>
        </div>
        <div id="doseweave-maps-status" style="margin-top:6px;padding:4px 10px;font-family:system-ui,-apple-system,sans-serif;font-size:12px;color:#475569;display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <span id="dw-status-text">Initializing DoseWeave Healthcare Maps…</span>
          <span id="dw-selection-text" style="font-weight:600;color:#0F172A;"></span>
        </div>
        <script>
          (function () {{
            const MAPS_ORIGIN = {json.dumps(maps_origin)};
            const FALLBACK_PARENT_ORIGIN = {json.dumps(parent_origin)};
            const BASE_EMBED_URL = {json.dumps(embed_url)};
            const INITIAL_MESSAGE = {json.dumps(initial_context_msg)};

            const frame = document.getElementById("doseweave-maps-frame");
            const statusText = document.getElementById("dw-status-text");
            const selectionText = document.getElementById("dw-selection-text");

            // Resolve the exact active browser origin (supports both localhost:8501 & 127.0.0.1:8501)
            const detectedOrigin =
              window.location && window.location.origin && window.location.origin !== "null"
                ? window.location.origin
                : FALLBACK_PARENT_ORIGIN;

            try {{
              const srcUrl = new URL(BASE_EMBED_URL);
              srcUrl.searchParams.set("parentOrigin", detectedOrigin);
              frame.src = srcUrl.toString();
            }} catch (_err) {{
              frame.src = BASE_EMBED_URL;
            }}

            let contextSent = false;
            function sendInitialContext() {{
              if (!frame || !frame.contentWindow || contextSent) return;
              contextSent = true;
              frame.contentWindow.postMessage(INITIAL_MESSAGE, MAPS_ORIGIN);
            }}

            frame.addEventListener("load", function () {{
              if (frame.contentWindow) {{
                frame.contentWindow.postMessage({{ type: "doseweave:ping" }}, MAPS_ORIGIN);
              }}
            }});

            window.addEventListener("message", function (event) {{
              if (event.origin !== MAPS_ORIGIN) return;
              if (!frame || event.source !== frame.contentWindow) return;

              const data = event.data;
              if (!data || typeof data.type !== "string") return;

              if (data.type === "doseweave:map-ready") {{
                statusText.textContent = "Map ready · Search a city/PIN, detect GPS, or click the map pin";
                sendInitialContext();
              }} else if (data.type === "doseweave:location-changed" && data.payload) {{
                const p = data.payload;
                const label = typeof p.label === "string" ? p.label : "Custom coordinates";
                const rad = p.radiusKm || "";
                statusText.textContent = "Searching near " + label + (rad ? " (" + rad + " km)" : "");
              }} else if (data.type === "doseweave:facility-selected" && data.payload) {{
                const f = data.payload;
                const dist = typeof f.distanceKm === "number" ? " · " + f.distanceKm.toFixed(1) + " km" : "";
                selectionText.textContent = "Selected: " + (f.name || "Facility") + dist;
              }} else if (data.type === "doseweave:error" && data.payload) {{
                statusText.textContent = "Provider notice: " + (data.payload.message || "Lookup error");
              }}
            }});
          }})();
        </script>
        """,
        height=iframe_height,
    )

