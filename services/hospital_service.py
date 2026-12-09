"""
DoseWeave - Healthcare Maps Integration & Facility Service
Connects the DoseWeave Streamlit clinical application with the dedicated
DoseWeave Healthcare Maps web application (/ for standalone, /embed for iframe)
and manages automatic local process startup, health checks, and API delegation.
"""

from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlparse

import requests
from dotenv import load_dotenv

from utils.logging_config import logger

load_dotenv()

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAPS_DIR = os.path.join(ROOT_DIR, "maps")
MAPS_LOG_PATH = os.path.join(ROOT_DIR, "data", "maps_server.log")

VALID_CATEGORIES = (
    "all",
    "hospital",
    "clinic",
    "pharmacy",
    "diagnostic",
    "blood_bank",
    "emergency",
)
VALID_RADII_KM = (1, 2, 5, 10, 20, 50)
VALID_THEMES = ("light", "dark", "system")

_SERVER_LOCK = threading.Lock()
_SPAWNED_MAPS_PROCESS: Optional[subprocess.Popen] = None
_SPAWNED_LOG_HANDLE = None


def _cleanup_maps_process() -> None:
    """Terminate the locally spawned DoseWeave Maps server cleanly on exit."""
    global _SPAWNED_MAPS_PROCESS, _SPAWNED_LOG_HANDLE
    proc = _SPAWNED_MAPS_PROCESS
    _SPAWNED_MAPS_PROCESS = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if _SPAWNED_LOG_HANDLE is not None:
        try:
            _SPAWNED_LOG_HANDLE.close()
        except Exception:
            pass
        _SPAWNED_LOG_HANDLE = None


atexit.register(_cleanup_maps_process)


def get_maps_base_url() -> str:
    """Returns the configured base URL for DoseWeave Healthcare Maps."""
    raw = os.getenv("DOSEWEAVE_MAPS_URL", "http://localhost:5173").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return "http://localhost:5173"


def get_app_base_url() -> str:
    """Returns the configured exact origin of the host Streamlit application."""
    render_url = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    raw = (
        os.getenv("APP_BASE_URL", "").strip()
        or render_url
        or "http://localhost:8501"
    ).rstrip("/")
    if render_url and ("localhost" in raw or "127.0.0.1" in raw):
        raw = render_url
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return "http://localhost:8501"


def normalize_category(category: Optional[str]) -> str:
    val = (category or "all").strip().lower()
    return val if val in VALID_CATEGORIES else "all"


def normalize_radius_km(radius_km: Optional[int | float | str]) -> int:
    try:
        numeric = int(round(float(radius_km)))
    except (TypeError, ValueError):
        return 10
    if numeric in VALID_RADII_KM:
        return numeric
    return min(VALID_RADII_KM, key=lambda r: abs(r - numeric))


def is_maps_server_reachable(base_url: Optional[str] = None, timeout: float = 0.8) -> bool:
    """Probes whether the DoseWeave Healthcare Maps server is accepting connections."""
    target = (base_url or get_maps_base_url()).rstrip("/")
    parsed = urlparse(target)
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            with socket.create_connection((host, port), timeout=min(0.25, timeout)):
                return True
        except OSError:
            return False
    try:
        resp = requests.get(f"{target}/embed", timeout=timeout)
        return 200 <= resp.status_code < 400
    except Exception:
        return False


def _find_node_binary() -> Optional[str]:
    """Locates Node.js executable on PATH or standard Windows install/tooling directories."""
    node_bin = shutil.which("node")
    if node_bin:
        return node_bin
    if os.name == "nt":
        import glob as _glob
        fixed_candidates = [
            r"C:\Program Files\nodejs\node.exe",
            r"C:\Program Files (x86)\nodejs\node.exe",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "nodejs", "node.exe"),
            os.path.join(os.environ.get("NVM_SYMLINK", ""), "node.exe") if os.environ.get("NVM_SYMLINK") else "",
            os.path.join(os.environ.get("USERPROFILE", ""), "scoop", "shims", "node.exe"),
        ]
        for cand in fixed_candidates:
            if cand and os.path.exists(cand):
                return cand
        pw_cands = sorted(
            _glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright-go", "*", "node.exe")),
            reverse=True,
        )
        for cand in pw_cands:
            if os.path.exists(cand):
                return cand
    return None


def _resolve_node_command(port: int) -> Optional[Tuple[List[str], str]]:
    """Builds the safest local command to start the Vite/TanStack Start maps server."""
    if not os.path.exists(os.path.join(MAPS_DIR, "package.json")):
        return None
    if not os.path.isdir(os.path.join(MAPS_DIR, "node_modules")):
        return None

    vite_bin = os.path.join(MAPS_DIR, "node_modules", "vite", "bin", "vite.js")
    node_bin = _find_node_binary()

    if node_bin and os.path.exists(vite_bin):
        return [node_bin, vite_bin, "dev", "--port", str(port), "--strictPort"], "node+vite"

    npm_bin = shutil.which("npm.cmd") if os.name == "nt" else shutil.which("npm")
    if not npm_bin and os.name == "nt":
        candidate_npm = r"C:\Program Files\nodejs\npm.cmd"
        if os.path.exists(candidate_npm):
            npm_bin = candidate_npm

    if npm_bin:
        return [npm_bin, "run", "dev", "--", "--port", str(port), "--strictPort"], "npm"
    return None


def ensure_maps_server_running(timeout_seconds: float = 40.0) -> Tuple[bool, str]:
    """
    Ensures the DoseWeave Healthcare Maps app is reachable.
    If DOSEWEAVE_MAPS_URL targets localhost/127.0.0.1 and is not running yet,
    automatically starts the bundled `maps/` Vite server in the background.

    Returns:
        (is_ready, status_or_base_url_or_error_message)
    """
    global _SPAWNED_MAPS_PROCESS, _SPAWNED_LOG_HANDLE

    maps_url = get_maps_base_url()
    if is_maps_server_reachable(maps_url, timeout=0.8):
        return True, maps_url

    parsed = urlparse(maps_url)
    host = (parsed.hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False, f"Configured external DoseWeave Maps host ({maps_url}) is currently unreachable."

    port = parsed.port or 5173

    with _SERVER_LOCK:
        if is_maps_server_reachable(maps_url, timeout=0.8):
            return True, maps_url

        if not os.path.exists(os.path.join(MAPS_DIR, "package.json")):
            return False, f"DoseWeave Maps workspace not found at {MAPS_DIR}."

        if not os.path.isdir(os.path.join(MAPS_DIR, "node_modules")):
            return False, "Maps dependencies are not installed. Run `cd maps && npm install`."

        if _SPAWNED_MAPS_PROCESS is None or _SPAWNED_MAPS_PROCESS.poll() is not None:
            resolved = _resolve_node_command(port)
            if not resolved:
                return False, "Node.js / npm was not found on PATH to launch the DoseWeave Maps server."

            cmd, launch_mode = resolved
            os.makedirs(os.path.dirname(MAPS_LOG_PATH), exist_ok=True)
            if _SPAWNED_LOG_HANDLE is not None:
                try:
                    _SPAWNED_LOG_HANDLE.close()
                except Exception:
                    pass
            _SPAWNED_LOG_HANDLE = open(MAPS_LOG_PATH, "a", encoding="utf-8", buffering=1)

            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            child_env = os.environ.copy()
            exe_dir = os.path.dirname(cmd[0]) if cmd else ""
            if exe_dir and os.path.isdir(exe_dir):
                child_env["PATH"] = f"{exe_dir}{os.pathsep}{child_env.get('PATH', '')}"
            try:
                _SPAWNED_MAPS_PROCESS = subprocess.Popen(
                    cmd,
                    cwd=MAPS_DIR,
                    env=child_env,
                    stdout=_SPAWNED_LOG_HANDLE,
                    stderr=subprocess.STDOUT,
                    creationflags=creationflags,
                )
                logger.info(
                    f"Started DoseWeave Healthcare Maps server ({launch_mode}, pid={_SPAWNED_MAPS_PROCESS.pid}) on port {port}"
                )
            except Exception as exc:
                logger.error(f"Failed to start DoseWeave Maps server: {exc}")
                return False, f"Could not start local DoseWeave Maps server: {exc}"

    deadline = time.monotonic() + max(2.0, timeout_seconds)
    while time.monotonic() < deadline:
        if is_maps_server_reachable(maps_url, timeout=0.8):
            return True, maps_url
        if _SPAWNED_MAPS_PROCESS is not None and _SPAWNED_MAPS_PROCESS.poll() is not None:
            return False, (
                f"Local DoseWeave Maps server exited with code {_SPAWNED_MAPS_PROCESS.returncode}. "
                f"Check {MAPS_LOG_PATH} or run `cd maps && npm run dev`."
            )
        time.sleep(0.35)

    return False, (
        f"Timed out waiting for DoseWeave Maps at {maps_url}. "
        "Start it manually with `cd maps && npm run dev`."
    )


def build_embed_url(
    base_url: Optional[str] = None,
    *,
    category: str = "all",
    radius_km: int = 10,
    theme: str = "light",
    compact: bool = True,
    parent_origin: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    label: Optional[str] = None,
    specialty: Optional[str] = None,
    query: Optional[str] = None,
) -> str:
    """
    Constructs a sanitized /embed URL for DoseWeave Healthcare Maps containing
    strictly non-sensitive UI/map preferences (never patient records or credentials).
    """
    target = (base_url or get_maps_base_url()).rstrip("/")
    safe_theme = theme if theme in VALID_THEMES else "light"
    params: Dict[str, str] = {
        "category": normalize_category(category),
        "radius": str(normalize_radius_km(radius_km)),
        "theme": safe_theme,
        "compact": "1" if compact else "0",
        "parentOrigin": (parent_origin or get_app_base_url()).rstrip("/"),
    }

    if lat is not None and lng is not None:
        try:
            f_lat, f_lng = float(lat), float(lng)
            if -90.0 <= f_lat <= 90.0 and -180.0 <= f_lng <= 180.0:
                params["lat"] = f"{f_lat:.6f}"
                params["lng"] = f"{f_lng:.6f}"
                if label and label.strip():
                    params["label"] = label.strip()[:120]
        except (TypeError, ValueError):
            pass

    if specialty and specialty.strip():
        params["specialty"] = specialty.strip()[:80]
    if query and query.strip():
        params["q"] = query.strip()[:100]

    return f"{target}/embed?{urlencode(params)}"


def build_standalone_url(base_url: Optional[str] = None) -> str:
    """Returns the standalone / URL for DoseWeave Healthcare Maps."""
    return f"{(base_url or get_maps_base_url()).rstrip('/')}/"


def build_initial_context_message(
    *,
    category: str = "all",
    radius_km: int = 10,
    theme: str = "light",
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    location_label: Optional[str] = None,
    specialty: Optional[str] = None,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds the exact `doseweave:set-context` postMessage payload without sensitive keys."""
    payload: Dict[str, Any] = {
        "category": normalize_category(category),
        "radiusKm": normalize_radius_km(radius_km),
        "theme": theme if theme in VALID_THEMES else "light",
    }
    if lat is not None and lng is not None:
        try:
            f_lat, f_lng = float(lat), float(lng)
            if -90.0 <= f_lat <= 90.0 and -180.0 <= f_lng <= 180.0:
                payload["lat"] = f_lat
                payload["lng"] = f_lng
                if location_label and location_label.strip():
                    payload["locationLabel"] = location_label.strip()[:120]
        except (TypeError, ValueError):
            pass
    if specialty and specialty.strip():
        payload["specialty"] = specialty.strip()[:80]
    if query and query.strip():
        payload["query"] = query.strip()[:100]

    return {"type": "doseweave:set-context", "payload": payload}


class HospitalService:
    """
    Backwards-compatible facade backed by DoseWeave Healthcare Maps' real-time
    Overpass/Nominatim server APIs (zero fabricated facilities, ratings, or phones).
    """

    def get_maps_url(self) -> str:
        return get_maps_base_url()

    def ensure_ready(self, timeout_seconds: float = 15.0) -> Tuple[bool, str]:
        return ensure_maps_server_running(timeout_seconds=timeout_seconds)

    def reverse_geocode(self, lat: float, lng: float) -> Dict[str, str]:
        maps_url = get_maps_base_url()
        try:
            resp = requests.get(
                f"{maps_url}/api/geocode",
                params={"mode": "reverse", "lat": f"{lat:.6f}", "lng": f"{lng:.6f}"},
                timeout=8,
            )
            if resp.status_code == 200:
                payload = resp.json()
                res = payload.get("result") if payload.get("ok") else None
                if isinstance(res, dict):
                    return {
                        "city": res.get("city") or res.get("label") or "Current Location",
                        "region": res.get("state") or "",
                        "country": res.get("country") or "",
                        "zip": res.get("postcode") or "",
                        "display_name": res.get("displayName") or res.get("label") or "",
                    }
        except Exception as exc:
            logger.warning(f"Maps reverse geocode failed for ({lat}, {lng}): {exc}")

        return {
            "city": "Selected Coordinates",
            "region": "",
            "country": "",
            "zip": "",
            "display_name": f"{lat:.4f}° N, {lng:.4f}° E",
        }

    def geocode_location(self, query: str) -> Tuple[Optional[float], Optional[float]]:
        if not query or len(query.strip()) < 2:
            return None, None
        maps_url = get_maps_base_url()
        try:
            resp = requests.get(
                f"{maps_url}/api/geocode",
                params={"mode": "search", "q": query.strip(), "limit": "1"},
                timeout=10,
            )
            if resp.status_code == 200:
                payload = resp.json()
                results = payload.get("results") or []
                if payload.get("ok") and results:
                    return float(results[0]["lat"]), float(results[0]["lng"])
        except Exception as exc:
            logger.warning(f"Maps geocode failed for '{query}': {exc}")
        return None, None

    def search_nearby_hospitals(
        self,
        lat: float,
        lng: float,
        query_city: str = "",
        radius_m: int = 10000,
        emergency_mode: bool = False,
        max_results: int = 35,
    ) -> Optional[List[Dict[str, Any]]]:
        """Queries DoseWeave Healthcare Maps /api/facilities for genuine Overpass data."""
        maps_url = get_maps_base_url()
        radius_km = normalize_radius_km(max(1.0, radius_m / 1000.0))
        category = "emergency" if emergency_mode else "all"
        try:
            resp = requests.get(
                f"{maps_url}/api/facilities",
                params={
                    "lat": f"{lat:.6f}",
                    "lng": f"{lng:.6f}",
                    "radiusKm": str(radius_km),
                    "category": category,
                },
                timeout=35,
            )
            if resp.status_code != 200:
                logger.warning(f"Maps facility lookup failed with HTTP {resp.status_code}")
                return None

            payload = resp.json()
            if not payload.get("ok"):
                return None

            facilities = []
            for item in payload.get("facilities", [])[:max_results]:
                f_lat = item.get("lat")
                f_lng = item.get("lng")
                directions_url = (
                    f"https://www.google.com/maps/dir/?api=1&origin={lat:.6f},{lng:.6f}&destination={f_lat:.6f},{f_lng:.6f}"
                    if f_lat is not None and f_lng is not None
                    else "#"
                )
                facilities.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "address": item.get("address") or "Address not listed in OpenStreetMap",
                        "lat": f_lat,
                        "lng": f_lng,
                        "distance_km": item.get("distanceKm"),
                        "phone": item.get("phone"),
                        "website": item.get("website"),
                        "specialties": item.get("specialties") or [],
                        "opening_hours": item.get("openingHours"),
                        "emergency_status": item.get("emergencyStatus", "unknown"),
                        "category": item.get("category"),
                        "directions_url": directions_url,
                        "source": payload.get("providerUsed") or "OpenStreetMap Overpass API",
                    }
                )
            return facilities
        except Exception as exc:
            logger.error(f"Maps facility proxy error: {exc}")
            return None


hospital_service = HospitalService()
