"""
DoseWeave - Floating Chat Assistant Launcher (Post-Login)
Renders a circular floating DoseWeave logo button at the bottom-right that opens
a rectangular in-page iframe panel within the website with a top Close button.

Note on Streamlit lifecycle:
`components.html` runs inside an ephemeral sandboxed iframe that Streamlit may
re-mount across reruns. Therefore DOM state (`drawer.style.display`,
`iframe.dataset.loaded`) lives on the parent document elements and click handlers
are refreshed/installed into the parent document on every render so the button
never goes stale across page changes or reruns.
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
                  var win = window.parent || window;
                  try { if (window.top && window.top.document) win = window.top; } catch (_e0) {}
                  var doc = win.document;
                  var existing = doc.getElementById("doseweave-chat-root");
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
              var win = window.parent || window;
              try {{ if (window.top && window.top.document) win = window.top; }} catch (_e0) {{}}
              var doc = win.document;

              var CHAT_URL = {json.dumps(CHAT_IFRAME_URL)};
              var LOGO_SRC = {json.dumps(logo_src)};

              var root = doc.getElementById("doseweave-chat-root");
              var panel = doc.getElementById("doseweave-chat-drawer");
              var iframe = doc.getElementById("doseweave-chat-iframe");
              var btn = doc.getElementById("doseweave-chat-btn");
              var closeBtn = doc.getElementById("doseweave-chat-close");

              if (!root || !panel || !iframe || !btn || !closeBtn) {{
                if (root) root.remove();

                root = doc.createElement("div");
                root.id = "doseweave-chat-root";
                root.style.cssText = "position:fixed;right:24px;bottom:24px;z-index:2147483000;pointer-events:auto;font-family:'Plus Jakarta Sans',Inter,system-ui,sans-serif;";

                panel = doc.createElement("div");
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
                  "z-index:2147483001"
                ].join(";");

                var header = doc.createElement("div");
                header.style.cssText = "display:flex;align-items:center;justify-content:space-between;padding:10px 14px;background:linear-gradient(135deg,#0F172A 0%,#1E293B 100%);color:#F8FAFC;flex-shrink:0;";

                var titleWrap = doc.createElement("div");
                titleWrap.style.cssText = "display:flex;align-items:center;gap:8px;font-weight:700;font-size:13px;";
                if (LOGO_SRC) {{
                  var hImg = doc.createElement("img");
                  hImg.src = LOGO_SRC;
                  hImg.alt = "DoseWeave";
                  hImg.style.cssText = "width:22px;height:22px;object-fit:contain;border-radius:4px;";
                  titleWrap.appendChild(hImg);
                }}
                var titleText = doc.createElement("span");
                titleText.textContent = "DoseWeave Assistant";
                titleWrap.appendChild(titleText);

                closeBtn = doc.createElement("button");
                closeBtn.id = "doseweave-chat-close";
                closeBtn.type = "button";
                closeBtn.textContent = "✕";
                closeBtn.title = "Close";
                closeBtn.setAttribute("aria-label", "Close chat");
                closeBtn.style.cssText = "background:rgba(255,255,255,0.12);border:none;color:#F8FAFC;font-size:14px;font-weight:700;cursor:pointer;width:28px;height:28px;border-radius:6px;display:flex;align-items:center;justify-content:center;";

                header.appendChild(titleWrap);
                header.appendChild(closeBtn);

                iframe = doc.createElement("iframe");
                iframe.id = "doseweave-chat-iframe";
                iframe.title = "DoseWeave Chat Assistant";
                iframe.style.cssText = "width:100%;flex:1;border:0;background:#FFFFFF;";
                iframe.allow = "clipboard-write; microphone";

                panel.appendChild(header);
                panel.appendChild(iframe);

                btn = doc.createElement("button");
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
                  var img = doc.createElement("img");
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

                btn.onmouseenter = function () {{
                  btn.style.transform = "scale(1.06)";
                  btn.style.boxShadow = "0 12px 28px rgba(37,99,235,0.36)";
                }};
                btn.onmouseleave = function () {{
                  btn.style.transform = "scale(1)";
                  btn.style.boxShadow = "0 8px 24px rgba(37,99,235,0.28)";
                }};

                root.appendChild(panel);
                root.appendChild(btn);
                doc.body.appendChild(root);
              }}

              // Install controller directly in parent window realm so detached Streamlit
              // component iframes can never kill the button click handler.
              if (!win.__dwChatParentReady && !doc.getElementById("doseweave-chat-ctrl-script")) {{
                var ctrlScript = doc.createElement("script");
                ctrlScript.id = "doseweave-chat-ctrl-script";
                ctrlScript.textContent =
                  "(function(){{" +
                  "  var U=" + JSON.stringify(CHAT_URL) + ";" +
                  "  window.__dwChatParentReady=true;" +
                  "  window.__dwChatToggle=function(fo){{" +
                  "    var d=document.getElementById('doseweave-chat-drawer');" +
                  "    var f=document.getElementById('doseweave-chat-iframe');" +
                  "    if(!d||!f)return;" +
                  "    var cur=(d.style.display==='flex');" +
                  "    var nx=(typeof fo==='boolean')?fo:!cur;" +
                  "    if(nx){{if(f.dataset.loaded!=='1'||!f.src){{f.src=U;f.dataset.loaded='1';}}d.style.display='flex';}}" +
                  "    else{{d.style.display='none';}}" +
                  "  }};" +
                  "  var b=document.getElementById('doseweave-chat-btn');" +
                  "  var c=document.getElementById('doseweave-chat-close');" +
                  "  if(b)b.onclick=function(e){{if(e&&e.stopPropagation)e.stopPropagation();window.__dwChatToggle();}};" +
                  "  if(c)c.onclick=function(e){{if(e&&e.stopPropagation)e.stopPropagation();window.__dwChatToggle(false);}};" +
                  "}})();";
                (doc.head || doc.body).appendChild(ctrlScript);
              }}

              // Fallback controller ONLY if parent inline script tag was blocked by CSP
              if (!win.__dwChatParentReady) {{
                win.__dwChatToggle = function (forceOpen) {{
                  var d = doc.getElementById("doseweave-chat-drawer");
                  var f = doc.getElementById("doseweave-chat-iframe");
                  if (!d || !f) return;
                  var currentlyOpen = (d.style.display === "flex");
                  var nextOpen = (typeof forceOpen === "boolean") ? forceOpen : !currentlyOpen;
                  if (nextOpen) {{
                    if (f.dataset.loaded !== "1" || !f.src) {{
                      f.src = CHAT_URL;
                      f.dataset.loaded = "1";
                    }}
                    d.style.display = "flex";
                  }} else {{
                    d.style.display = "none";
                  }}
                }};
                btn.onclick = function (e) {{
                  if (e && e.stopPropagation) e.stopPropagation();
                  if (win.__dwChatToggle) win.__dwChatToggle();
                }};
                closeBtn.onclick = function (e) {{
                  if (e && e.stopPropagation) e.stopPropagation();
                  if (win.__dwChatToggle) win.__dwChatToggle(false);
                }};
              }} else {{
                btn.setAttribute("onclick", "event&&event.stopPropagation&&event.stopPropagation();window.__dwChatToggle&&window.__dwChatToggle();");
                closeBtn.setAttribute("onclick", "event&&event.stopPropagation&&event.stopPropagation();window.__dwChatToggle&&window.__dwChatToggle(false);");
              }}
            }} catch (_e) {{}}
          }})();
        </script>
        """,
        height=0,
        width=0,
    )
