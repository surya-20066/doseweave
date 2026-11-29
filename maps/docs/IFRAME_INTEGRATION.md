# DoseWeave Iframe Integration Guide (Python Streamlit Host)

This document describes how to embed the `/embed` route of **DoseWeave Healthcare Maps** inside an existing Python Streamlit application safely, with responsive sizing, geolocation & fullscreen support, and exact-origin `postMessage` synchronization.

## 1. Routes

- `/` — Standalone DoseWeave Healthcare Maps application.
- `/embed` — Embed-optimized Healthcare Maps view for iframe integration inside DoseWeave.

## 2. Allowed Origins & Configuration

Set `VITE_ALLOWED_PARENT_ORIGINS` in `.env` to a comma-separated list of exact parent origins allowed to send/receive `postMessage` updates with `/embed` (wildcard `*` is explicitly rejected):

```env
VITE_ALLOWED_PARENT_ORIGINS=https://app.doseweave.com,http://localhost:8501
```

Also configure HTTP response headers at your reverse proxy / hosting layer for `/embed`:

```http
Content-Security-Policy: frame-ancestors 'self' https://app.doseweave.com http://localhost:8501;
Permissions-Policy: geolocation=(self "https://app.doseweave.com" "http://localhost:8501"), fullscreen=(self "https://app.doseweave.com" "http://localhost:8501")
```

> Do **not** set `X-Frame-Options: DENY` or `SAMEORIGIN` if Streamlit is hosted on a different origin.

## 3. URL Query Parameters Supported by `/embed`

All parameters are non-sensitive UI/map preferences only. Never pass patient records, credentials, or auth tokens in iframe URLs.

| Parameter      | Example                     | Description                                                                      |
| -------------- | --------------------------- | -------------------------------------------------------------------------------- |
| `lat`, `lng`   | `17.6868`, `83.2185`        | Optional initial map center coordinates                                          |
| `label`        | `Visakhapatnam`             | Display label for initial coordinates                                            |
| `radius`       | `10`                        | One of `1`, `2`, `5`, `10`, `20`, `50` (km)                                      |
| `category`     | `hospital`                  | `all`, `hospital`, `clinic`, `pharmacy`, `diagnostic`, `blood_bank`, `emergency` |
| `specialty`    | `Cardiology`                | Optional specialty filter                                                        |
| `q`            | `Apollo`                    | Optional facility name filter                                                    |
| `theme`        | `light` / `dark` / `system` | Initial theme preference                                                         |
| `compact`      | `1`                         | Enables tighter compact header spacing inside small iframe containers            |
| `parentOrigin` | `http://localhost:8501`     | Parent origin hint (still verified against `VITE_ALLOWED_PARENT_ORIGINS`)        |

## 4. Python Streamlit Integration Snippet

Use `streamlit.components.v1.html` (rather than plain `st.iframe` when you need `allow="geolocation; fullscreen"` and `postMessage` synchronization):

```python
import json
from urllib.parse import urlencode
import streamlit as st
import streamlit.components.v1 as components

MAPS_ORIGIN = "http://localhost:5173"  # Replace with your deployed DoseWeave Maps origin
PARENT_ORIGIN = "http://localhost:8501"  # Exact origin of your Streamlit app

query = urlencode({
    "theme": "light",
    "radius": "10",
    "category": "all",
    "compact": "1",
    "parentOrigin": PARENT_ORIGIN,
})

iframe_src = f"{MAPS_ORIGIN}/embed?{query}"

# Optional dynamic preferences pushed from DoseWeave once doseweave:map-ready fires
initial_context = {
    "type": "doseweave:set-context",
    "payload": {
        "lat": 17.6868,
        "lng": 83.2185,
        "locationLabel": "Visakhapatnam, Andhra Pradesh",
        "radiusKm": 10,
        "category": "hospital",
        "theme": "light",
    },
}

components.html(
    f"""
    <div style="width:100%;height:720px;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
      <iframe
        id="doseweave-maps-frame"
        src="{iframe_src}"
        title="DoseWeave Healthcare Maps"
        style="width:100%;height:100%;border:0;"
        allow="geolocation; fullscreen"
        allowfullscreen
        loading="lazy"
        referrerpolicy="strict-origin-when-cross-origin"
      ></iframe>
    </div>
    <script>
      (function () {{
        const MAPS_ORIGIN = {json.dumps(MAPS_ORIGIN)};
        const frame = document.getElementById("doseweave-maps-frame");
        const initialMessage = {json.dumps(initial_context)};

        window.addEventListener("message", function (event) {{
          if (event.origin !== MAPS_ORIGIN) return;
          if (!frame || event.source !== frame.contentWindow) return;

          const data = event.data;
          if (!data || typeof data.type !== "string") return;

          if (data.type === "doseweave:map-ready") {{
            frame.contentWindow.postMessage(initialMessage, MAPS_ORIGIN);
          }} else if (data.type === "doseweave:facility-selected") {{
            console.log("Selected facility:", data.payload);
          }} else if (data.type === "doseweave:location-changed") {{
            console.log("Map location updated:", data.payload);
          }}
        }});
      }})();
    </script>
    """,
    height=740,
)
```

## 5. `postMessage` Contract

### Outbound (Iframe -> Parent)

- `doseweave:map-ready`: Fired when Leaflet finishes mounting (and in response to `doseweave:ping`).
- `doseweave:location-changed`: Fired when location, radius, or category updates (`{ lat, lng, label, radiusKm, category }`).
- `doseweave:facility-selected`: Fired when a user selects a facility (`{ id, name, category, lat, lng, distanceKm, phone, emergencyStatus }`).
- `doseweave:error`: Fired on non-sensitive provider error states (`{ type, message }`).

### Inbound (Parent -> Iframe)

- `doseweave:ping`: Requests an immediate `doseweave:map-ready` acknowledgement.
- `doseweave:set-context` / `doseweave:update-preferences`: Updates `lat`, `lng`, `locationLabel`, `category`, `specialty`, `radiusKm`, `theme`, and `query`. Sensitive keys (tokens, secrets, patient/prescription identifiers) are ignored and stripped.
