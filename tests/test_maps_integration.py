"""
Unit tests verifying DoseWeave Healthcare Maps integration, sanitization,
fallback URL normalization, and removal of legacy Folium/fabricated hospital code.
"""

import ast
import os
import unittest
from unittest.mock import patch

from services.hospital_service import (
    HospitalService,
    build_embed_url,
    build_initial_context_message,
    build_standalone_url,
    get_app_base_url,
    get_maps_base_url,
    normalize_category,
    normalize_radius_km,
)


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestMapsIntegration(unittest.TestCase):
    def test_01_url_helpers_and_defaults(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOSEWEAVE_MAPS_URL", None)
            os.environ.pop("APP_BASE_URL", None)
            self.assertEqual(get_maps_base_url(), "http://localhost:5173")
            self.assertEqual(get_app_base_url(), "http://localhost:8501")

        with patch.dict(os.environ, {"DOSEWEAVE_MAPS_URL": "http://127.0.0.1:4173/"}):
            self.assertEqual(get_maps_base_url(), "http://127.0.0.1:4173")

        with patch.dict(os.environ, {"DOSEWEAVE_MAPS_URL": "not-a-valid-url"}):
            self.assertEqual(get_maps_base_url(), "http://localhost:5173")

    def test_02_normalization_categories_and_radii(self):
        self.assertEqual(normalize_category("EMERGENCY"), "emergency")
        self.assertEqual(normalize_category("invalid-cat"), "all")
        self.assertEqual(normalize_radius_km(10), 10)
        self.assertEqual(normalize_radius_km(18), 20)
        self.assertEqual(normalize_radius_km(None), 10)

    def test_03_build_embed_url_and_context_message_are_non_sensitive(self):
        url = build_embed_url(
            base_url="http://localhost:5173",
            category="hospital",
            radius_km=20,
            theme="dark",
            compact=True,
            parent_origin="http://localhost:8501",
            lat=17.6868,
            lng=83.2185,
            label="Visakhapatnam",
            specialty="Cardiology",
            query="Apollo",
        )
        self.assertTrue(url.startswith("http://localhost:5173/embed?"))
        self.assertIn("category=hospital", url)
        self.assertIn("radius=20", url)
        self.assertIn("theme=dark", url)
        self.assertIn("compact=1", url)
        self.assertIn("parentOrigin=http%3A%2F%2Flocalhost%3A8501", url)
        self.assertIn("lat=17.686800", url)
        self.assertIn("lng=83.218500", url)
        self.assertIn("specialty=Cardiology", url)
        self.assertNotIn("patient", url.lower())
        self.assertNotIn("token", url.lower())

        msg = build_initial_context_message(
            category="emergency",
            radius_km=10,
            theme="light",
            lat=17.385,
            lng=78.4867,
            location_label="Hyderabad",
        )
        self.assertEqual(msg["type"], "doseweave:set-context")
        self.assertEqual(msg["payload"]["category"], "emergency")
        self.assertEqual(msg["payload"]["radiusKm"], 10)
        self.assertEqual(msg["payload"]["locationLabel"], "Hyderabad")
        self.assertEqual(build_standalone_url("http://localhost:5173"), "http://localhost:5173/")

    def test_04_nearby_hospitals_page_uses_embed_not_folium(self):
        page_path = os.path.join(ROOT_DIR, "pages", "nearby_hospitals.py")
        with open(page_path, "r", encoding="utf-8") as fh:
            source = fh.read()

        tree = ast.parse(source)
        imported_modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module.split(".")[0])

        self.assertNotIn("folium", imported_modules)
        self.assertNotIn("streamlit_folium", imported_modules)
        self.assertIn('allow="geolocation; fullscreen"', source)
        self.assertIn("doseweave:map-ready", source)
        self.assertIn("tel:112", source)

    def test_05_hospital_service_delegates_without_fabricated_data(self):
        svc = HospitalService()
        with patch("services.hospital_service.requests.get") as mock_get:
            mock_get.return_value.status_code = 200
            mock_get.return_value.json.return_value = {
                "ok": True,
                "providerUsed": "https://overpass-api.de/api/interpreter",
                "facilities": [
                    {
                        "id": "osm:way/1001",
                        "name": "King George Hospital",
                        "address": "Maharanipeta, Visakhapatnam",
                        "lat": 17.7105,
                        "lng": 83.3168,
                        "distanceKm": 10.7,
                        "phone": None,
                        "website": None,
                        "specialties": ["Cardiology"],
                        "openingHours": None,
                        "emergencyStatus": "yes",
                        "category": "hospital",
                    }
                ],
            }
            rows = svc.search_nearby_hospitals(17.6868, 83.2185, radius_m=15000, emergency_mode=True)
            self.assertIsNotNone(rows)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["name"], "King George Hospital")
            self.assertIsNone(rows[0]["phone"])
            self.assertIn("https://www.google.com/maps/dir/", rows[0]["directions_url"])

    def test_06_node_discovery_and_vite_resolution(self):
        from services.hospital_service import _find_node_binary, _resolve_node_command
        node_bin = _find_node_binary()
        self.assertTrue(node_bin and os.path.exists(node_bin), f"Expected Node.js executable, got {node_bin}")
        resolved = _resolve_node_command(5173)
        self.assertIsNotNone(resolved)
        cmd, mode = resolved
        self.assertEqual(mode, "node+vite")
        self.assertIn("5173", cmd)


if __name__ == "__main__":
    unittest.main()
