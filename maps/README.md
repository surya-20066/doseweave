# DoseWeave Healthcare Maps

Real-time interactive healthcare facility locator built with TanStack Start, React, Tailwind CSS v4, Leaflet, and OpenStreetMap (Overpass API + Nominatim). Designed to run both standalone (`/`) and embedded inside a Python Streamlit DoseWeave host (`/embed`).

## Features

- **Real-Time OpenStreetMap Retrieval**: Searches live hospitals, clinics, pharmacies, diagnostic centres, blood banks, and emergency-tagged facilities via Overpass API with multi-mirror fallback (`overpass-api.de`, `maps.mail.ru`, `overpass.openstreetmap.fr`, `overpass.kumi.systems`), bounded retries, TTL caching, request cancellation (`AbortController`), and aligned timeouts (25s Overpass QL timeout, 32s HTTP timeout).
- **Accurate Non-Fabricated Data**: Displays genuine OSM-supplied facility names, addresses, phone numbers (`tel:`), websites, specialties (`healthcare:speciality`), opening hours, emergency tags, and explicitly labeled **straight-line** Haversine distances alongside Google Maps directions links.
- **Interactive Leaflet Map**: Asynchronous SSR-safe Leaflet initialization, category markers, deduplication of overlapping OSM records, zoom/recenter/fullscreen controls (with iframe CSS fallback), click-to-pick coordinates, and "Search this area" on pan.
- **Location & Search**: Browser GPS detection with explicit permission/iframe error handling (never substitutes an unrelated silent default location), city/locality/address/6-digit Indian PIN code search via Nominatim (1 req/sec rate-limited), facility name search, and 1 / 2 / 5 / 10 / 20 / 50 km radius selection.
- **Emergency Assistance (SOS 112)**: Always-accessible SOS dialog supporting India's national emergency number **112** (plus 108/102) and nearby emergency facilities even when map tiles or Overpass APIs fail.
- **Streamlit Iframe Integration (`/embed`)**: Responsive layout, exact-origin `postMessage` bridge (`doseweave:map-ready`, `doseweave:set-context`, `doseweave:update-preferences`, `doseweave:location-changed`, `doseweave:facility-selected`), URL preference params, and strict exclusion of patient records/credentials. See [docs/IFRAME_INTEGRATION.md](docs/IFRAME_INTEGRATION.md).

## Requirements & Portability

This repository runs completely standalone with **zero paid APIs, subscriptions, or external platform dependencies**.

- Node.js `>= 20` and npm `>= 10`

## Environment Variables

Copy `.env.example` to `.env` if customizing origins or OSM endpoints:

```sh
cp .env.example .env
```

- `VITE_ALLOWED_PARENT_ORIGINS`: Comma-separated exact origins allowed to exchange `postMessage` events with `/embed` (e.g., `http://localhost:8501,https://app.doseweave.com`). Wildcard `*` is rejected.
- `OVERPASS_ENDPOINTS` _(optional)_: Comma-separated Overpass interpreter URLs for server-side proxy fallback.
- `OSM_USER_AGENT` _(optional)_: Compliant `User-Agent` header sent server-side to Nominatim and Overpass.

## Local Installation & Startup

```sh
npm install
npm run dev
```

Open:

- Standalone app: `http://localhost:5173/`
- Embed route: `http://localhost:5173/embed`

## Production Build & Preview

```sh
npm run build
npm run preview
```

## Testing & Verification

```sh
npm test
npm run lint
```
