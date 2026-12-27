"""ASGI integration tests for webmap.backend.main (security, wiring, performance)."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import change_detection  # noqa: E402
import compliance  # noqa: E402
import cost_surface  # noqa: E402
import database  # noqa: E402
import impact  # noqa: E402
import metrics_hansen  # noqa: E402
import route  # noqa: E402
import route_local  # noqa: E402
from tests.ee_mock import MockEEModule, MockFeatureCollection  # noqa: E402
from tile_server.cache import default_tile_cache  # noqa: E402
import webmap.backend.main as backend_main  # noqa: E402


class ASGIResponse:
    """Captured ASGI HTTP response."""

    def __init__(self, status: int, headers: List[Tuple[bytes, bytes]], body: bytes) -> None:
        self.status_code = status
        self.raw_headers = headers
        self.headers: Dict[str, str] = {}
        for k, v in headers:
            self.headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        self.content = body

    def json(self) -> Any:
        raw = self.content
        if self.headers.get("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))

    @property
    def text(self) -> str:
        raw = self.content
        if self.headers.get("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


def asgi_request(
    method: str,
    path: str,
    query_string: str = "",
    headers: Optional[Dict[str, str]] = None,
    json_body: Any = None,
) -> ASGIResponse:
    """Invoke `backend_main.app` directly over ASGI without requiring httpx."""
    body_bytes = b""
    req_headers: List[Tuple[bytes, bytes]] = []
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        req_headers.append((b"content-type", b"application/json"))
        req_headers.append((b"content-length", str(len(body_bytes)).encode("ascii")))

    if headers:
        explicit_keys = {k.lower().encode("latin-1") for k in headers}
        req_headers = [pair for pair in req_headers if pair[0] not in explicit_keys]
        for k, v in headers.items():
            req_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "headers": req_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }

    sent_status = 500
    sent_headers: List[Tuple[bytes, bytes]] = []
    chunks: List[bytes] = []
    body_sent = False

    async def receive() -> Dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: Dict[str, Any]) -> None:
        nonlocal sent_status, sent_headers
        if message["type"] == "http.response.start":
            sent_status = int(message["status"])
            sent_headers = list(message.get("headers", []))
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(backend_main.app(scope, receive, send))
    return ASGIResponse(sent_status, sent_headers, b"".join(chunks))


def asgi_streamed_request(
    method: str,
    path: str,
    body_chunks: List[bytes],
    headers: Optional[Dict[str, str]] = None,
) -> ASGIResponse:
    """Invoke `backend_main.app` with streamed body chunks and no Content-Length header."""
    req_headers: List[Tuple[bytes, bytes]] = [(b"content-type", b"application/json")]
    if headers:
        explicit_keys = {k.lower().encode("latin-1") for k in headers}
        req_headers = [pair for pair in req_headers if pair[0] not in explicit_keys]
        for k, v in headers.items():
            req_headers.append((k.lower().encode("latin-1"), v.encode("latin-1")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": req_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }

    sent_status = 500
    sent_headers: List[Tuple[bytes, bytes]] = []
    out_chunks: List[bytes] = []
    idx = 0

    async def receive() -> Dict[str, Any]:
        nonlocal idx
        if idx < len(body_chunks):
            chunk = body_chunks[idx]
            idx += 1
            return {
                "type": "http.request",
                "body": chunk,
                "more_body": idx < len(body_chunks),
            }
        return {"type": "http.disconnect"}

    async def send(message: Dict[str, Any]) -> None:
        nonlocal sent_status, sent_headers
        if message["type"] == "http.response.start":
            sent_status = int(message["status"])
            sent_headers = list(message.get("headers", []))
        elif message["type"] == "http.response.body":
            out_chunks.append(message.get("body", b""))

    asyncio.run(backend_main.app(scope, receive, send))
    return ASGIResponse(sent_status, sent_headers, b"".join(out_chunks))


class TestApiSecurityPerf(unittest.TestCase):
    """Security, wiring, and performance verification against webmap.backend.main.app."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_file = Path(self._tmpdir.name) / "api_test.db"
        self._orig_db_path = database.DB_PATH
        self._orig_ee_init = backend_main._ee_initialized

        database.DB_PATH = str(self._db_file)
        database.invalidate_region_cache()
        database.init_db()

        backend_main._invalidate_states_payload_cache()
        backend_main._invalidate_districts_payload_cache()
        with backend_main._jobs_lock:
            backend_main.jobs.clear()
        default_tile_cache.clear()
        backend_main._ee_initialized = True

        # Seed temp DB with >500 bytes of state/district GeoJSON so GZipMiddleware triggers
        poly = {
            "type": "Polygon",
            "coordinates": [[[85.0, 25.0], [85.5, 25.0], [85.5, 25.5], [85.0, 25.5], [85.0, 25.0]]],
        }
        database.upsert_states_bulk([
            {"name": "Bihar", "code": "BR", "geometry": poly, "area_ha": 9416300.0},
            {"name": "Jharkhand", "code": "JH", "geometry": poly, "area_ha": 7971600.0},
            {"name": "Karnataka", "code": "KA", "geometry": poly, "area_ha": 19179100.0},
            {"name": "Kerala", "code": "KL", "geometry": poly, "area_ha": 3886300.0},
        ])
        database.upsert_districts_bulk([
            {"state_name": "Bihar", "name": "Patna", "code": "PT", "geometry": poly, "area_ha": 320200.0},
            {"state_name": "Bihar", "name": "Gaya", "code": "GY", "geometry": poly, "area_ha": 497600.0},
        ])
        database.upsert_metrics(
            region_type="state",
            region_name="Bihar",
            year_start=2015,
            year_end=2024,
            scale_used=30,
            metrics={
                "forestAreaHa": 738000.0,
                "forestCoverPct": 7.84,
                "annualLossHa": 120.0,
                "netChangeHa": -1200.0,
                "trendData": [{"year": 2015, "forestAreaHa": 739200.0}, {"year": 2024, "forestAreaHa": 738000.0}],
            },
            state_name=None,
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        database.upsert_metrics(
            region_type="district",
            region_name="Patna",
            year_start=2015,
            year_end=2024,
            scale_used=30,
            metrics={
                "forestAreaHa": 2450.0,
                "forestCoverPct": 0.77,
                "annualLossHa": 5.0,
                "netChangeHa": -40.0,
                "trendData": [{"year": 2024, "forestAreaHa": 2450.0}],
            },
            state_name="Bihar",
            method="hansen_gfc",
            tree_cover_threshold=30,
        )

    def tearDown(self) -> None:
        database.invalidate_region_cache()
        database.DB_PATH = self._orig_db_path
        backend_main._invalidate_states_payload_cache()
        backend_main._invalidate_districts_payload_cache()
        with backend_main._jobs_lock:
            backend_main.jobs.clear()
        default_tile_cache.clear()
        backend_main._ee_initialized = self._orig_ee_init
        self._tmpdir.cleanup()

    # ----------------------------------------
    # Security checks
    # ----------------------------------------
    def test_cors_policy_and_security_headers(self) -> None:
        # Allowed origin
        res_ok = asgi_request("GET", "/health", headers={"Origin": "http://localhost:8000"})
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(res_ok.headers.get("access-control-allow-origin"), "http://localhost:8000")
        self.assertNotIn("access-control-allow-credentials", res_ok.headers)
        self.assertEqual(res_ok.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(res_ok.headers.get("x-frame-options"), "DENY")
        self.assertEqual(res_ok.headers.get("referrer-policy"), "strict-origin-when-cross-origin")
        self.assertIn("default-src 'self'", res_ok.headers.get("content-security-policy", ""))
        self.assertEqual(
            res_ok.headers.get("permissions-policy"),
            "geolocation=(), microphone=(), camera=()",
        )

        # /api/* defaults to Cache-Control: no-store unless explicitly set
        res_stats = asgi_request("GET", "/api/cache/stats")
        self.assertEqual(res_stats.status_code, 200)
        self.assertEqual(res_stats.headers.get("cache-control"), "no-store")

        # /api/states and /api/districts preserve public, max-age=3600
        res_states = asgi_request("GET", "/api/states")
        self.assertEqual(res_states.headers.get("cache-control"), "public, max-age=3600")
        res_dists = asgi_request("GET", "/api/districts", query_string="state=Bihar")
        self.assertEqual(res_dists.headers.get("cache-control"), "public, max-age=3600")

        # Disallowed origin
        res_bad = asgi_request("GET", "/health", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(res_bad.status_code, 200)
        self.assertNotIn("access-control-allow-origin", res_bad.headers)
        self.assertNotIn("access-control-allow-credentials", res_bad.headers)

    def test_sanitized_500_does_not_leak_internal_secret(self) -> None:
        secret = "SUPER_SECRET_INTERNAL_TOKEN_98765"
        with patch.object(backend_main, "get_metrics_stats", side_effect=RuntimeError(f"boom {secret}")):
            res = asgi_request("GET", "/api/cache/stats")
        self.assertEqual(res.status_code, 500)
        self.assertNotIn(secret, res.text)
        self.assertIn("Failed to retrieve cache statistics", res.text)

    def test_input_validation_bounds_payload_size_years_and_empty_accuracy(self) -> None:
        # Out-of-bounds coordinates on /api/route -> 422
        res_oob = asgi_request(
            "POST",
            "/api/route",
            json_body={"start": [10.0, 20.0], "end": [77.1, 20.1], "infrastructure_type": "road"},
        )
        self.assertEqual(res_oob.status_code, 422)

        # Invalid years on /api/change -> 422
        valid_poly = {
            "type": "Polygon",
            "coordinates": [[[77.0, 20.0], [77.2, 20.0], [77.2, 20.2], [77.0, 20.2], [77.0, 20.0]]],
        }
        res_bad_yr = asgi_request(
            "POST",
            "/api/change",
            json_body={"geometry": valid_poly, "year_before": 2022, "year_after": 2019},
        )
        self.assertEqual(res_bad_yr.status_code, 422)

        # >500 KB GeoJSON payload -> 422 on POST, 400 on GET /api/metrics
        ring = [[77.0 + (i % 100) * 0.001, 20.0 + (i // 100) * 0.001] for i in range(35000)]
        ring.append(ring[0])
        huge_poly = {"type": "Polygon", "coordinates": [ring]}
        self.assertGreater(len(json.dumps(huge_poly).encode("utf-8")), 500 * 1024)

        res_huge_post = asgi_request("POST", "/api/change", json_body={"geometry": huge_poly})
        self.assertEqual(res_huge_post.status_code, 422)

        huge_str = json.dumps(huge_poly)
        res_huge_get = asgi_request("GET", "/api/metrics", query_string=f"geometry={huge_str}")
        self.assertEqual(res_huge_get.status_code, 400)

        # Empty /api/accuracy -> 400
        for empty_payload in ([], {}, {"type": "FeatureCollection", "features": []}, None):
            res_acc = asgi_request("POST", "/api/accuracy", json_body={"reference_samples": empty_payload})
            self.assertEqual(res_acc.status_code, 400)

    def test_request_body_size_cap_413_and_recursion_and_array_bounds(self) -> None:
        # 1. Oversized Content-Length -> HTTP 413
        res_cl_413 = asgi_request(
            "POST",
            "/api/change",
            headers={"Content-Length": str(backend_main.MAX_REQUEST_BODY_BYTES + 1)},
            json_body={"region_type": "state", "region_name": "Bihar"},
        )
        self.assertEqual(res_cl_413.status_code, 413)

        # 1b. Conflicting duplicate Content-Length headers -> HTTP 400
        dup_scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/change",
            "raw_path": b"/api/change",
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", b"2"),
                (b"content-length", b"100"),
            ],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000),
        }
        dup_status = 500

        async def _dup_receive() -> Dict[str, Any]:
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def _dup_send(message: Dict[str, Any]) -> None:
            nonlocal dup_status
            if message["type"] == "http.response.start":
                dup_status = int(message["status"])

        asyncio.run(backend_main.app(dup_scope, _dup_receive, _dup_send))
        self.assertEqual(dup_status, 400)

        # 2. Streamed chunks without Content-Length exceeding 1 MiB -> HTTP 413
        big_chunk = b"x" * (600 * 1024)
        res_stream_413 = asgi_streamed_request(
            "POST",
            "/api/change",
            [big_chunk, big_chunk],
        )
        self.assertEqual(res_stream_413.status_code, 413)

        # 3. Deeply nested GeometryCollection (depth > 8) -> ValueError / HTTP 422
        nested: Dict[str, Any] = {"type": "Point", "coordinates": [77.1, 20.1]}
        for _ in range(10):
            nested = {"type": "GeometryCollection", "geometries": [nested]}
        with self.assertRaises(ValueError):
            backend_main._validate_geojson_in_india(nested)
        res_nested = asgi_request("POST", "/api/change", json_body={"geometry": nested})
        self.assertEqual(res_nested.status_code, 422)

        # 4. Array & string bounds
        res_weights = asgi_request(
            "POST",
            "/api/route/tradeoff",
            json_body={"start": [77.0, 20.0], "end": [77.1, 20.1], "weights": [1.0] * 21},
        )
        self.assertEqual(res_weights.status_code, 422)

        res_route_coords = asgi_request(
            "POST",
            "/api/impact",
            json_body={"route_coords": [[77.0, 20.0]] * 2001},
        )
        self.assertEqual(res_route_coords.status_code, 422)

        res_pred_labels = asgi_request(
            "POST",
            "/api/accuracy",
            json_body={
                "reference_samples": [1, 0],
                "predicted_labels": [1] * 5001,
            },
        )
        self.assertEqual(res_pred_labels.status_code, 422)

        res_samples_cap = asgi_request(
            "POST",
            "/api/accuracy",
            json_body={
                "reference_samples": [{"label": 1}] * 2001,
                "predicted_labels": [1] * 2001,
            },
        )
        self.assertEqual(res_samples_cap.status_code, 422)

        res_region_name = asgi_request(
            "POST",
            "/api/metrics",
            json_body={
                "region_type": "state",
                "region_name": "A" * 121,
                "use_hansen": True,
            },
        )
        self.assertEqual(res_region_name.status_code, 422)

        # Invalid job_id UUID format -> HTTP 422
        res_bad_uuid = asgi_request("GET", "/api/metrics/status/not-a-uuid")
        self.assertEqual(res_bad_uuid.status_code, 422)

    def test_tile_bounds_zoom_redirect_and_token_redaction(self) -> None:
        # Out-of-India tile -> 400
        res_oob_tile = asgi_request("GET", "/tiles/forest-cover/5/0/0.png")
        self.assertEqual(res_oob_tile.status_code, 400)

        # Zoom > 18 -> 400
        res_zoom_tile = asgi_request("GET", "/tiles/forest-cover/19/0/0.png")
        self.assertEqual(res_zoom_tile.status_code, 400)

        # Upstream RequestException with ?token=... must redact token in logs and raised message
        mock_ee = MockEEModule()
        secret_token = "SECRET_GEE_TILE_TOKEN_ABC123"
        exc_msg = (
            f"Connection failed for https://earthengine.googleapis.com/map/m1/5/23/14"
            f"?token={secret_token}&fmt=png"
        )
        with (
            patch.object(metrics_hansen, "ee", mock_ee),
            patch.object(
                backend_main._http_session,
                "get",
                side_effect=backend_main.requests.RequestException(exc_msg),
            ) as mock_get,
            self.assertLogs("forestwatch.backend", level=logging.WARNING) as captured_logs,
        ):
            res_err = asgi_request("GET", "/tiles/forest-cover/5/23/14.png", query_string="year=2024")

        self.assertEqual(res_err.status_code, 500)
        self.assertNotIn(secret_token, res_err.text)
        joined_logs = "\n".join(captured_logs.output)
        self.assertNotIn(secret_token, joined_logs)
        self.assertIn("token=[REDACTED]", joined_logs)
        self.assertFalse(mock_get.call_args.kwargs.get("allow_redirects", True))

    def test_tiles_proxy_returns_png_bytes_no_token_redirect_and_cache_hit(self) -> None:
        mock_ee = MockEEModule()
        fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRmockpngdata"
        fake_http_resp = MagicMock()
        fake_http_resp.status_code = 200
        fake_http_resp.content = fake_png
        fake_http_resp.raise_for_status = MagicMock()

        with (
            patch.object(metrics_hansen, "ee", mock_ee),
            patch.object(cost_surface, "ee", mock_ee),
            patch.object(backend_main._http_session, "get", return_value=fake_http_resp) as mock_get,
        ):
            r1 = asgi_request("GET", "/tiles/forest-cover/5/23/14.png", query_string="year=2024")
            r2 = asgi_request("GET", "/tiles/forest-cover/5/23/14.png", query_string="year=2024")
            r_loss = asgi_request("GET", "/tiles/forest-loss/5/23/14.png", query_string="year=2024")
            r_cost = asgi_request(
                "GET", "/tiles/cost-surface/5/23/14.png", query_string="year=2024&infrastructure_type=railway"
            )

        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.headers.get("content-type"), "image/png")
        self.assertEqual(r1.headers.get("cache-control"), "public, max-age=3600")
        self.assertNotIn("location", r1.headers)
        self.assertNotIn("token=", str(r1.headers))
        self.assertEqual(r1.content, fake_png)

        # Tile cache hit avoids second requests.Session.get call for same tile
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.content, fake_png)
        # 1 call for forest-cover (cached on r2) + 1 for forest-loss + 1 for cost-surface = 3 total
        self.assertEqual(mock_get.call_count, 3)
        self.assertEqual(r_loss.status_code, 200)
        self.assertEqual(r_cost.status_code, 200)

    def test_bounded_jobs_eviction(self) -> None:
        base_time = time.time()
        with backend_main._jobs_lock:
            backend_main.jobs.clear()
            for idx in range(backend_main.MAX_JOBS + 25):
                backend_main._create_job(f"job-{idx}", {"idx": idx})
            self.assertLessEqual(len(backend_main.jobs), backend_main.MAX_JOBS)
            # Oldest jobs evicted
            self.assertNotIn("job-0", backend_main.jobs)
            self.assertIn(f"job-{backend_main.MAX_JOBS + 24}", backend_main.jobs)

            # Force one job to be expired (> JOB_TTL_SECONDS) and verify _get_job prunes it
            backend_main.jobs["expired-job"] = {
                "status": "completed",
                "created_at": base_time - backend_main.JOB_TTL_SECONDS - 10,
            }
        self.assertIsNone(backend_main._get_job("expired-job"))

    # ----------------------------------------
    # Endpoint wiring checks
    # ----------------------------------------
    def test_health_states_districts_and_cached_metrics_wiring(self) -> None:
        health = asgi_request("GET", "/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        states = asgi_request("GET", "/api/states")
        self.assertEqual(states.status_code, 200)
        states_json = states.json()
        self.assertEqual(len(states_json["features"]), 4)

        dists = asgi_request("GET", "/api/districts", query_string="state=Bihar")
        self.assertEqual(dists.status_code, 200)
        patna = next(
            f for f in dists.json()["features"] if f["properties"]["ADM2_NAME"] == "Patna"
        )
        self.assertAlmostEqual(patna["properties"]["forestAreaHa"], 2450.0)

        cached_metrics = asgi_request(
            "POST",
            "/api/metrics",
            json_body={
                "region_type": "state",
                "region_name": "Bihar",
                "year_start": 2015,
                "year_end": 2024,
                "use_hansen": True,
            },
        )
        self.assertEqual(cached_metrics.status_code, 200)
        self.assertTrue(cached_metrics.json()["fromCache"])
        self.assertAlmostEqual(cached_metrics.json()["forestAreaHa"], 738000.0)

        # Uncached geometry -> async job + polling + GET /api/metrics happy path
        mock_ee = MockEEModule(reduce_region_fn=lambda bands, _g: {b: 500.0 for b in bands})
        poly = {
            "type": "Polygon",
            "coordinates": [[[77.1, 20.1], [77.2, 20.1], [77.2, 20.2], [77.1, 20.2], [77.1, 20.1]]],
        }
        with (
            patch.object(backend_main, "ee", mock_ee),
            patch.object(metrics_hansen, "ee", mock_ee),
        ):
            async_res = asgi_request(
                "POST",
                "/api/metrics",
                json_body={"geometry": poly, "year_start": 2022, "year_end": 2024, "use_hansen": True},
            )
            self.assertEqual(async_res.status_code, 200)
            job_id = async_res.json()["job_id"]
            self.assertEqual(async_res.json()["status"], "pending")

            # Wait briefly for background thread executor to finish
            status_body: Dict[str, Any] = {}
            for _ in range(50):
                st = asgi_request("GET", f"/api/metrics/status/{job_id}")
                self.assertEqual(st.status_code, 200)
                status_body = st.json()
                if status_body["status"] in ("completed", "failed"):
                    break
                time.sleep(0.02)
            self.assertEqual(status_body["status"], "completed")
            self.assertAlmostEqual(status_body["result"]["forestAreaHa"], 500.0)

            get_res = asgi_request(
                "GET",
                "/api/metrics",
                query_string=f"geometry={json.dumps(poly)}&year_start=2022&year_end=2024",
            )
            self.assertEqual(get_res.status_code, 200)
            self.assertAlmostEqual(get_res.json()["forestAreaHa"], 500.0)

    def test_route_wiring_normalization_alternatives_and_fallback(self) -> None:
        h, w = 25, 25
        cost_arr = [[1.0 for _ in range(w)] for _ in range(h)]
        slope_arr = [[0.5 for _ in range(w)] for _ in range(h)]
        mock_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {"properties": {"cost": cost_arr, "slope": slope_arr}},
            reduce_region_fn=lambda bands, _g: {b: 42.0 for b in bands},
        )

        with (
            patch.object(backend_main, "ee", mock_ee),
            patch.object(route, "ee", mock_ee),
            patch.object(route_local, "ee", mock_ee),
            patch.object(metrics_hansen, "ee", mock_ee),
        ):
            # Test 'railway' normalization -> rail (max_gradient_deg=2.0) and alternativeRoutes
            with patch.object(
                backend_main, "compute_route_local", wraps=backend_main.compute_route_local
            ) as spy_local:
                res_rail = asgi_request(
                    "POST",
                    "/api/route",
                    json_body={
                        "start": [77.0, 20.0],
                        "end": [77.05, 20.05],
                        "infrastructure_type": "railway",
                        "use_local_routing": True,
                    },
                )
                self.assertEqual(res_rail.status_code, 200)
                body = res_rail.json()
                self.assertEqual(body["method"], "local_dijkstra")
                self.assertIn("alternativeRoutes", body)
                self.assertGreaterEqual(len(body["alternativeRoutes"]), 1)
                passed_cfg = spy_local.call_args[0][1]
                self.assertEqual(passed_cfg.max_gradient_deg, 2.0)

            # Test 'road' config (max_gradient_deg=30.0)
            with patch.object(
                backend_main, "compute_route_local", wraps=backend_main.compute_route_local
            ) as spy_road:
                res_road = asgi_request(
                    "POST",
                    "/api/route",
                    json_body={
                        "start": [77.0, 20.0],
                        "end": [77.05, 20.05],
                        "infrastructure_type": "road",
                        "use_local_routing": True,
                    },
                )
                self.assertEqual(res_road.status_code, 200)
                self.assertEqual(spy_road.call_args[0][1].max_gradient_deg, 30.0)

            # Test local_dijkstra_fallback preservation
            bad_ee = MockEEModule(
                sample_rectangle_fn=lambda _reg: {"properties": {}},
                reduce_region_fn=lambda bands, _g: {b: 10.0 for b in bands},
            )
            with (
                patch.object(backend_main, "ee", bad_ee),
                patch.object(route, "ee", bad_ee),
                patch.object(route_local, "ee", bad_ee),
                patch.object(metrics_hansen, "ee", bad_ee),
            ):
                res_fb = asgi_request(
                    "POST",
                    "/api/route",
                    json_body={
                        "start": [77.0, 20.0],
                        "end": [77.05, 20.05],
                        "infrastructure_type": "road",
                        "use_local_routing": True,
                    },
                )
            self.assertEqual(res_fb.status_code, 200)
            fb_body = res_fb.json()
            self.assertEqual(fb_body["method"], "local_dijkstra_fallback")
            self.assertIn("fallback_reason", fb_body)

    def test_route_compare_tradeoff_infra_types_and_r2_errors(self) -> None:
        h, w = 30, 30
        forest_arr = [[0.0 for _ in range(w)] for _ in range(h)]
        for r in range(10, 20):
            for c in range(12, 18):
                forest_arr[r][c] = 60.0
        prot_arr = [[0.0 for _ in range(w)] for _ in range(h)]
        water_arr = [[0.0 for _ in range(w)] for _ in range(h)]
        slope_arr = [[0.5 for _ in range(w)] for _ in range(h)]
        cost_arr = [[1.0 + forest_arr[r][c] for c in range(w)] for r in range(h)]

        mock_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {
                "properties": {
                    "cost": cost_arr,
                    "slope": slope_arr,
                    "forest_cost": forest_arr,
                    "protected_cost": prot_arr,
                    "water_cost": water_arr,
                }
            },
            reduce_region_fn=lambda bands, _g: {b: 25.0 for b in bands},
        )

        with (
            patch.object(backend_main, "ee", mock_ee),
            patch.object(route, "ee", mock_ee),
            patch.object(route_local, "ee", mock_ee),
            patch.object(metrics_hansen, "ee", mock_ee),
        ):
            # 1. POST /api/route/compare executes only 1 sampleRectangle call
            mock_ee.tracker.reset()
            res_cmp = asgi_request(
                "POST",
                "/api/route/compare",
                json_body={
                    "start": [77.01, 20.05],
                    "end": [77.09, 20.05],
                    "infrastructure_type": "railway",
                    "buffer_km": 5.0,
                    "routing_scale": 100,
                    "auto_knee": True,
                },
            )
            self.assertEqual(res_cmp.status_code, 200, res_cmp.text)
            self.assertEqual(mock_ee.tracker.sample_rectangle_calls, 1)
            cmp_body = res_cmp.json()
            self.assertEqual(cmp_body["method"], "local_dijkstra_compare")
            self.assertEqual(cmp_body["infrastructureType"], "rail")
            self.assertIn("kneeWeight", cmp_body)
            self.assertIn("tradeoffSweep", cmp_body)
            self.assertGreaterEqual(len(cmp_body["tradeoffSweep"]), 1)
            self.assertIn("presetMetadata", cmp_body)
            for preset_key in ("fastest", "balanced", "greenest"):
                self.assertIn(preset_key, cmp_body)
                self.assertIn("forestSegments", cmp_body[preset_key])
                self.assertIn("impactComponents", cmp_body[preset_key])
            self.assertIn("savings", cmp_body["comparison"])
            self.assertIn("balancedVsFastest", cmp_body["comparison"]["savings"])
            self.assertIn("greenestVsFastest", cmp_body["comparison"]["savings"])

            # 2. POST /api/route/tradeoff executes 1 sampleRectangle call and omits path_coords
            mock_ee.tracker.reset()
            res_sw = asgi_request(
                "POST",
                "/api/route/tradeoff",
                json_body={
                    "start": [77.01, 20.05],
                    "end": [77.09, 20.05],
                    "infrastructure_type": "pipeline",
                    "buffer_km": 5.0,
                    "routing_scale": 100,
                    "weights": [0.0, 2.5, 10.0],
                },
            )
            self.assertEqual(res_sw.status_code, 200, res_sw.text)
            self.assertEqual(mock_ee.tracker.sample_rectangle_calls, 1)
            sw_body = res_sw.json()
            self.assertEqual(sw_body["method"], "local_dijkstra_sweep")
            self.assertEqual(sw_body["infrastructureType"], "pipeline")
            self.assertEqual(len(sw_body["sweep"]), 3)
            self.assertIn("kneeWeight", sw_body)
            for item in sw_body["sweep"]:
                self.assertIn("weight", item)
                self.assertIn("distance_km", item)
                self.assertIn("forest_ha", item)
                self.assertNotIn("path_coords", item)

            # 3. pipeline & transmission acceptance on /api/route with B1/W1/U7/P3 fields
            for infra in ("pipeline", "transmission"):
                res_inf = asgi_request(
                    "POST",
                    "/api/route",
                    json_body={
                        "start": [77.01, 20.05],
                        "end": [77.09, 20.05],
                        "infrastructure_type": infra,
                        "preset": "balanced",
                        "forest_weight": 3.5,
                        "buffer_km": 5.0,
                        "routing_scale": 100,
                        "use_local_routing": True,
                    },
                )
                self.assertEqual(res_inf.status_code, 200, res_inf.text)
                inf_body = res_inf.json()
                self.assertEqual(inf_body["method"], "local_dijkstra")
                self.assertEqual(inf_body["preset"], "balanced")
                self.assertIn("forestSegments", inf_body)
                self.assertIn("impactComponents", inf_body)
                self.assertEqual(inf_body["directRoute"]["baselineType"], "terrain_fastest")

            # 4. R2 validation: out-of-bounds -> 400, identical start/end -> 422
            res_oob_cmp = asgi_request(
                "POST",
                "/api/route/compare",
                json_body={"start": [10.0, 20.0], "end": [77.1, 20.1]},
            )
            self.assertEqual(res_oob_cmp.status_code, 400)
            self.assertIn("Point outside India bounds", res_oob_cmp.json()["detail"])

            res_oob_sw = asgi_request(
                "POST",
                "/api/route/tradeoff",
                json_body={"start": [77.1, 20.1], "end": [120.0, 20.1]},
            )
            self.assertEqual(res_oob_sw.status_code, 400)
            self.assertIn("Point outside India bounds", res_oob_sw.json()["detail"])

            res_same_cmp = asgi_request(
                "POST",
                "/api/route/compare",
                json_body={"start": [77.05, 20.05], "end": [77.05, 20.05]},
            )
            self.assertEqual(res_same_cmp.status_code, 422)
            self.assertIn("No path found", res_same_cmp.json()["detail"])

            res_same_sw = asgi_request(
                "POST",
                "/api/route/tradeoff",
                json_body={"start": [77.05, 20.05], "end": [77.05, 20.05]},
            )
            self.assertEqual(res_same_sw.status_code, 422)
            self.assertIn("No path found", res_same_sw.json()["detail"])

        # 5. R2 unreachable route (steep slope wall blocks rail max_gradient_deg=2.0) -> 422
        wall_slope = [[0.0 for _ in range(w)] for _ in range(h)]
        for r in range(h):
            wall_slope[r][15] = 25.0
        wall_ee = MockEEModule(
            sample_rectangle_fn=lambda _reg: {
                "properties": {
                    "cost": cost_arr,
                    "slope": wall_slope,
                    "forest_cost": forest_arr,
                    "protected_cost": prot_arr,
                    "water_cost": water_arr,
                }
            },
        )
        with (
            patch.object(backend_main, "ee", wall_ee),
            patch.object(route_local, "ee", wall_ee),
            patch.object(metrics_hansen, "ee", wall_ee),
        ):
            res_blocked = asgi_request(
                "POST",
                "/api/route/compare",
                json_body={
                    "start": [77.01, 20.05],
                    "end": [77.09, 20.05],
                    "infrastructure_type": "rail",
                    "buffer_km": 5.0,
                },
            )
            self.assertEqual(res_blocked.status_code, 422)
            self.assertEqual(
                res_blocked.json()["detail"],
                "No path found — try a wider search corridor or adjust infrastructure constraints.",
            )

        # 6. Sanitized 500 on unexpected compare/tradeoff error without secret leakage
        secret = "TOP_SECRET_ROUTE_ERR_999"
        with patch.object(
            backend_main,
            "_fetch_local_cost_grid",
            side_effect=RuntimeError(f"boom {secret}"),
        ):
            res_sw_err = asgi_request(
                "POST",
                "/api/route/tradeoff",
                json_body={"start": [77.01, 20.05], "end": [77.09, 20.05]},
            )
        self.assertEqual(res_sw_err.status_code, 500)
        self.assertNotIn(secret, res_sw_err.text)

    def test_change_compliance_and_impact_wiring(self) -> None:
        def _reduce_region(bands, _geom):
            if "loss_between" in bands:
                return {"loss_between": 15.0}
            if "forest" in bands:
                return {"forest": 100.0}
            if "labels" in bands:
                return {"labels": 3}
            if "total" in bands:
                return {"total": 10.0, "inside": 6.0, "outside": 4.0}
            return {b: 8.5 for b in bands}

        def _fc_factory(source):
            if source == impact.WDPA_DATASET:
                return MockFeatureCollection(array_overrides={"NAME": ["Nagarhole National Park"]})
            if source == impact.ECOREGIONS_DATASET:
                return MockFeatureCollection(array_overrides={"ECO_NAME": ["Western Ghats"]})
            return None

        mock_ee = MockEEModule(reduce_region_fn=_reduce_region, fc_factory=_fc_factory)
        aoi = {
            "type": "Polygon",
            "coordinates": [[[76.1, 12.0], [76.2, 12.0], [76.2, 12.1], [76.1, 12.1], [76.1, 12.0]]],
        }
        line = {"type": "LineString", "coordinates": [[76.1, 12.0], [76.2, 12.1]]}

        with (
            patch.object(backend_main, "ee", mock_ee),
            patch.object(change_detection, "ee", mock_ee),
            patch.object(compliance, "ee", mock_ee),
            patch.object(impact, "ee", mock_ee),
        ):
            r_change = asgi_request("POST", "/api/change", json_body={"geometry": aoi})
            self.assertEqual(r_change.status_code, 200)
            self.assertIn("clearingAreaHa", r_change.json())

            r_comp = asgi_request(
                "POST",
                "/api/compliance",
                json_body={"alignment_or_aoi": line, "buffer_width_m": 1000.0},
            )
            self.assertEqual(r_comp.status_code, 200)
            self.assertEqual(r_comp.json()["boundarySource"], "buffer_fallback")

            r_impact = asgi_request(
                "POST",
                "/api/impact",
                json_body={"aoi_geometry": aoi, "route_coords": [[76.1, 12.0], [76.2, 12.1]]},
            )
            self.assertEqual(r_impact.status_code, 200)
            self.assertIn("ecologicalRiskScore", r_impact.json())

    def test_change_large_state_resolution_accuracy_200_and_error_sanitization(self) -> None:
        # Seed a >500 KB state geometry directly in SQLite to verify POST /api/change
        # resolves it server-side via region_type/region_name without HTTP 422.
        large_ring = [
            [76.0 + (i % 200) * 0.005, 13.0 + (i // 200) * 0.005]
            for i in range(32000)
        ]
        large_ring.append(large_ring[0])
        large_poly = {"type": "Polygon", "coordinates": [large_ring]}
        self.assertGreater(len(json.dumps(large_poly).encode("utf-8")), backend_main.MAX_GEOJSON_BYTES)
        database.upsert_state("LargeTestState", "LT", large_poly, area_ha=100000.0)

        mock_ee = MockEEModule(reduce_region_fn=lambda bands, _g: {b: 14.0 for b in bands})
        with (
            patch.object(backend_main, "ee", mock_ee),
            patch.object(change_detection, "ee", mock_ee),
        ):
            r_state_change = asgi_request(
                "POST",
                "/api/change",
                json_body={"region_type": "state", "region_name": "LargeTestState"},
            )
            self.assertEqual(r_state_change.status_code, 200, r_state_change.text)
            self.assertIn("clearingAreaHa", r_state_change.json())

            # Unknown state -> 400
            r_missing_state = asgi_request(
                "POST",
                "/api/change",
                json_body={"region_type": "state", "region_name": "NoSuchState"},
            )
            self.assertEqual(r_missing_state.status_code, 400)

        # POST /api/accuracy happy-path (local predictions + mocked GEE)
        r_acc_local = asgi_request(
            "POST",
            "/api/accuracy",
            json_body={
                "reference_samples": [1, 1, 0, 0, 1],
                "predicted_labels": [1, 1, 0, 0, 1],
                "labels": [0, 1],
            },
        )
        self.assertEqual(r_acc_local.status_code, 200, r_acc_local.text)
        self.assertAlmostEqual(r_acc_local.json()["overallAccuracy"], 1.0)
        self.assertEqual(r_acc_local.json()["predictionSource"], "local_predictions")

        fc = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.1, 20.1]}, "properties": {"label": 1}},
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.2, 20.2]}, "properties": {"label": 0}},
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.3, 20.3]}, "properties": {"label": 1}},
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [77.4, 20.4]}, "properties": {"label": 0}},
            ],
        }
        with patch.dict(sys.modules, {"ee": mock_ee}):
            r_acc_gee = asgi_request(
                "POST",
                "/api/accuracy",
                json_body={"reference_samples": fc, "year": 2024},
            )
        self.assertEqual(r_acc_gee.status_code, 200, r_acc_gee.text)
        self.assertEqual(r_acc_gee.json()["predictionSource"], "gee_hansen_sampleRegions")

        # Unexpected ValueError detail from ee/numpy must NOT leak into HTTP 400 response
        leaked = "INTERNAL_EE_SECRET_VALUE_XYZ"
        with patch.object(
            backend_main,
            "evaluate_accuracy_metrics",
            side_effect=ValueError(f"ee internal {leaked}"),
        ):
            r_san = asgi_request(
                "POST",
                "/api/accuracy",
                json_body={"reference_samples": [1, 0], "predicted_labels": [1, 0]},
            )
        self.assertEqual(r_san.status_code, 400)
        self.assertNotIn(leaked, r_san.text)
        self.assertEqual(r_san.json()["detail"], "Invalid request parameters.")

    def test_metrics_backpressure_503(self) -> None:
        poly = {
            "type": "Polygon",
            "coordinates": [[[77.1, 20.1], [77.2, 20.1], [77.2, 20.2], [77.1, 20.2], [77.1, 20.1]]],
        }
        with backend_main._jobs_lock:
            backend_main._active_metrics_job_ids.update(
                f"busy-{i}" for i in range(backend_main.MAX_PENDING_METRICS_JOBS)
            )
        try:
            res_busy = asgi_request(
                "POST",
                "/api/metrics",
                json_body={"geometry": poly, "year_start": 2022, "year_end": 2024, "use_hansen": True},
            )
            self.assertEqual(res_busy.status_code, 503)
        finally:
            with backend_main._jobs_lock:
                backend_main._active_metrics_job_ids.clear()

    # ----------------------------------------
    # Performance checks
    # ----------------------------------------
    def test_gzip_compression_and_warm_endpoint_latency(self) -> None:
        # Warm caches first
        warm_s = asgi_request("GET", "/api/states", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(warm_s.status_code, 200)
        self.assertEqual(warm_s.headers.get("content-encoding"), "gzip")
        self.assertEqual(len(warm_s.json()["features"]), 4)

        warm_d = asgi_request("GET", "/api/districts", query_string="state=Bihar")
        self.assertEqual(warm_d.status_code, 200)

        t0 = time.perf_counter()
        r_states = asgi_request("GET", "/api/states", headers={"Accept-Encoding": "gzip"})
        states_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        r_dists = asgi_request("GET", "/api/districts", query_string="state=Bihar")
        dists_ms = (time.perf_counter() - t1) * 1000.0

        self.assertEqual(r_states.status_code, 200)
        self.assertEqual(r_dists.status_code, 200)
        self.assertLess(states_ms, 50.0, f"Warm /api/states too slow: {states_ms:.2f} ms")
        self.assertLess(dists_ms, 50.0, f"Warm /api/districts too slow: {dists_ms:.2f} ms")

        # Pre-compressed gzip cache invalidation on district metrics upsert
        r_dists_gz1 = asgi_request(
            "GET", "/api/districts", query_string="state=Bihar", headers={"Accept-Encoding": "gzip"}
        )
        self.assertEqual(r_dists_gz1.status_code, 200)
        self.assertEqual(r_dists_gz1.headers.get("content-encoding"), "gzip")

        backend_main._persist_named_metrics(
            region_type="district",
            region_name="Patna",
            state_name="Bihar",
            year_start=2015,
            year_end=2024,
            metrics={"forestAreaHa": 3100.0, "forestCoverPct": 0.97, "trendData": []},
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        r_dists_gz2 = asgi_request(
            "GET", "/api/districts", query_string="state=Bihar", headers={"Accept-Encoding": "gzip"}
        )
        self.assertEqual(r_dists_gz2.status_code, 200)
        self.assertEqual(r_dists_gz2.headers.get("content-encoding"), "gzip")
        patna_updated = next(
            f for f in r_dists_gz2.json()["features"] if f["properties"]["ADM2_NAME"] == "Patna"
        )
        self.assertAlmostEqual(patna_updated["properties"]["forestAreaHa"], 3100.0)


if __name__ == "__main__":
    unittest.main()
