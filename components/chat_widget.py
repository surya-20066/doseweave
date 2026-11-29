"""
DoseWeave - Floating Chat Assistant Launcher (Post-Login)
Renders a circular floating DoseWeave logo button at the bottom-right that opens
a rectangular in-page iframe panel within the website with a top Close button.
"""

import base64
import json
import os
import streamlit as st
import streamlit.components.v1 as components

CHAT_IFRAME_URL = "https://doseweave.lovable.app/chat/c819b76d9247"


@st.cache_data(show_spinner=False)
def _load_chat_logo_b64() -> str:
    logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "logo.png")
    if os.path.exists(logo_path):
        with open(logo_path, "rb") as f:
            return base64.b64encode(f.read()).decode()
    return ""


def render_floating_chat_widget(visible: bool) -> None:
    """
    Injects or removes the bottom-right floating circular DoseWeave logo button
    and rectangular in-page chat iframe panel with a top close button.
    """
    if not visible:
        components.html(
            """
            <script>
              (function () {
                try {
                  const doc = window.parent.document;
                  const existing = doc.getElementById("doseweave-chat-root");
                  if (existing) existing.remove();
                } catch (_e) {}
              })();
            </script>
            """,
            height=0,
            width=0,
        )
        return

    b64 = _load_chat_logo_b64()
    logo_src = f"data:image/png;base64,{b64}" if b64 else ""

    components.html(
        f"""
        <script>
          (function () {{
            try {{
              const doc = window.parent.document;
              if (doc.getElementById("doseweave-chat-root")) return;

              const CHAT_URL = {json.dumps(CHAT_IFRAME_URL)};
              const LOGO_SRC = {json.dumps(logo_src)};

              const root = doc.createElement("div");
              root.id = "doseweave-chat-root";
              root.style.cssText = "position:fixed;right:24px;bottom:24px;z-index:999999;font-family:'Plus Jakarta Sans',Inter,system-ui,sans-serif;";

              // Rectangular in-page iframe panel (hidden initially)
              const panel = doc.createElement("div");
              panel.id = "doseweave-chat-drawer";
              panel.style.cssText = [
                "display:none",
                "position:fixed",
                "right:24px",
                "bottom:96px",
                "width:420px",
                "max-width:calc(100vw - 32px)",
                "height:560px",
                "max-height:calc(100vh - 120px)",
                "background:#FFFFFF",
                "border:1px solid #CBD5E1",
                "border-radius:14px",
                "box-shadow:0 20px 45px rgba(15,23,42,0.22)",
                "overflow:hidden",
                "flex-direction:column",
                "z-index:999999"
              ].join(";");

              // Top header bar with Close button
              const header = doc.createElement("div");
              header.style.cssText = "display:flex;align-items:center;justify-content:space-between;padding:10px 14px;background:linear-gradient(135deg,#0F172A 0%,#1E293B 100%);color:#F8FAFC;flex-shrink:0;";

              const titleWrap = doc.createElement("div");
              titleWrap.style.cssText = "display:flex;align-items:center;gap:8px;font-weight:700;font-size:13px;";
              if (LOGO_SRC) {{
                const hImg = doc.createElement("img");
                hImg.src = LOGO_SRC;
                hImg.alt = "DoseWeave";
                hImg.style.cssText = "width:22px;height:22px;object-fit:contain;border-radius:4px;";
                titleWrap.appendChild(hImg);
              }}
              const titleText = doc.createElement("span");
              titleText.textContent = "DoseWeave Assistant";
              titleWrap.appendChild(titleText);

              const closeBtn = doc.createElement("button");
              closeBtn.type = "button";
              closeBtn.textContent = "✕";
              closeBtn.title = "Close";
              closeBtn.setAttribute("aria-label", "Close chat");
              closeBtn.style.cssText = "background:rgba(255,255,255,0.12);border:none;color:#F8FAFC;font-size:14px;font-weight:700;cursor:pointer;width:28px;height:28px;border-radius:6px;display:flex;align-items:center;justify-content:center;";

              header.appendChild(titleWrap);
              header.appendChild(closeBtn);

              const iframe = doc.createElement("iframe");
              iframe.title = "DoseWeave Chat Assistant";
              iframe.style.cssText = "width:100%;flex:1;border:0;background:#FFFFFF;";
              iframe.allow = "clipboard-write; microphone";

              panel.appendChild(header);
              panel.appendChild(iframe);

              // Circular round DoseWeave logo button
              const btn = doc.createElement("button");
              btn.id = "doseweave-chat-btn";
              btn.type = "button";
              btn.title = "Open DoseWeave Assistant";
              btn.setAttribute("aria-label", "Open DoseWeave Assistant");
              btn.style.cssText = [
                "width:60px",
                "height:60px",
                "border-radius:50%",
                "border:2px solid #DBEAFE",
                "background:#FFFFFF",
                "box-shadow:0 8px 24px rgba(37,99,235,0.28)",
                "cursor:pointer",
                "display:flex",
                "align-items:center",
                "justify-content:center",
                "padding:8px",
                "transition:transform 0.18s ease, box-shadow 0.18s ease"
              ].join(";");

              if (LOGO_SRC) {{
                const img = doc.createElement("img");
                img.src = LOGO_SRC;
                img.alt = "DoseWeave";
                img.style.cssText = "width:100%;height:100%;object-fit:contain;border-radius:50%;display:block;";
                btn.appendChild(img);
              }} else {{
                btn.textContent = "D";
                btn.style.fontWeight = "800";
                btn.style.fontSize = "22px";
                btn.style.color = "#2563EB";
              }}

              btn.addEventListener("mouseenter", function () {{
                btn.style.transform = "scale(1.06)";
                btn.style.boxShadow = "0 12px 28px rgba(37,99,235,0.36)";
              }});
              btn.addEventListener("mouseleave", function () {{
                btn.style.transform = "scale(1)";
                btn.style.boxShadow = "0 8px 24px rgba(37,99,235,0.28)";
              }});

              let isOpen = false;
              let loaded = false;
              function togglePanel(forceOpen) {{
                isOpen = typeof forceOpen === "boolean" ? forceOpen : !isOpen;
                if (isOpen) {{
                  if (!loaded) {{
                    iframe.src = CHAT_URL;
                    loaded = true;
                  }}
                  panel.style.display = "flex";
                }} else {{
                  panel.style.display = "none";
                }}
              }}

              btn.addEventListener("click", function () {{ togglePanel(); }});
              closeBtn.addEventListener("click", function () {{ togglePanel(false); }});

              root.appendChild(panel);
              root.appendChild(btn);
              doc.body.appendChild(root);
            }} catch (_e) {{}}
          }})();
        </script>
        """,
        height=0,
        width=0,
    )
