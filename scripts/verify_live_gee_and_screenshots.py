"""ForestWatch live GEE calibration (`B2`, `W2`) & UI screenshot (`R3`) runner.

CRS & Units:
    - All corridor cost grids and GeoJSON coordinates use ``EPSG:4326``.
    - Forest cover and avoided-clearing metrics are reported in hectares (``ha``);
      alignment lengths are reported in kilometers (``km``).
    - Adaptive routing scales (``600-1000 m``) keep GEE ``sampleRectangle``
      extractions below ``SAFE_ROUTING_PIXELS = 220,000``.

GEE vs. Local Processing Boundary:
    - ``--mode live`` (requires ``EE_PROJECT`` in environment; never hardcoded):
      1. Calls ``scripts/metrics_hansen.py:export_cost_grid_for_routing`` to
         assemble the multi-band GEE cost image (`cost`, `slope`,
         `forest_cost`, `protected_cost`, `water_cost`) server-side.
      2. Pulls one bounded ``np.float32`` grid per corridor via
         ``scripts/route_local.py:create_cost_grid_from_gee`` (`sampleRectangle`).
      3. Runs local A*/Dijkstra multi-preset calibration (``fastest``,
         ``balanced`` with Pareto knee sweep, ``greenest``) via
         ``route_local.compute_preset_routes``.
      4. Updates ``docs/calibration.md`` with observed live numbers inside a
         delimited live-run block (preserving offline model documentation).
      5. Starts ``uvicorn webmap.backend.main:app`` on localhost and drives
         headless Chrome/Edge over pure-stdlib WebSocket CDP to generate routes
         for Kochi ``[76.2673, 9.9312]`` -> Tuticorin ``[78.1348, 8.7642]`` and
         capture ``docs/screenshots/after_kerala_tuticorin.png``.
    - ``--mode offline-check`` (zero GEE calls, zero ``docs/`` mutations):
      Verifies CLI parsing, port/browser detection, report markdown
      formatting, mocked FastAPI ``/api/route/compare`` schema/response, and
      pure-stdlib CDP/HTML harness wiring using a temporary directory that is
      cleaned up automatically.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _path in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import metrics_hansen  # noqa: E402
import route_local  # noqa: E402

DEFAULT_SCREENSHOT_PATH = ROOT_DIR / "docs" / "screenshots" / "after_kerala_tuticorin.png"
DEFAULT_CALIBRATION_DOC = ROOT_DIR / "docs" / "calibration.md"
LIVE_SECTION_START = "<!-- LIVE_GEE_CALIBRATION_START -->"
LIVE_SECTION_END = "<!-- LIVE_GEE_CALIBRATION_END -->"

# 1x1 transparent PNG for offline tile interception in --mode offline-check
_TRANSPARENT_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "YAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

# Minimal Leaflet stub injected ONLY in --mode offline-check when intercepting CDN
_OFFLINE_LEAFLET_STUB_JS = """
window.L = (function() {
  function makeLayer() {
    return {
      addTo: function() { return this; },
      remove: function() { return this; },
      on: function() { return this; },
      bindTooltip: function() { return this; },
      setStyle: function() { return this; },
      bringToFront: function() { return this; },
      eachLayer: function() {},
      getBounds: function() { return { isValid: function() { return true; } }; }
    };
  }
  return {
    map: function(id) {
      var container = typeof id === 'string' ? document.getElementById(id) : id;
      var layers = new Set();
      return {
        on: function() { return this; },
        addLayer: function(l) { layers.add(l); return this; },
        removeLayer: function(l) { layers.delete(l); return this; },
        hasLayer: function(l) { return layers.has(l); },
        fitBounds: function() { return this; },
        getZoom: function() { return 6; },
        setZoom: function() {},
        zoomIn: function() {},
        zoomOut: function() {},
        getContainer: function() { return container || document.body; }
      };
    },
    tileLayer: function() { return makeLayer(); },
    geoJSON: function(geojson, opts) {
      var layer = makeLayer();
      if (opts && typeof opts.onEachFeature === 'function' && geojson) {
        var features = geojson.type === 'FeatureCollection'
          ? (geojson.features || [])
          : (geojson.type === 'Feature' ? [geojson] : [{ type: 'Feature', geometry: geojson, properties: {} }]);
        features.forEach(function(f) { opts.onEachFeature(f, makeLayer()); });
      }
      return layer;
    },
    marker: function() { return makeLayer(); },
    divIcon: function() { return {}; },
    featureGroup: function() { return makeLayer(); },
    latLngBounds: function() {
      return { isValid: function() { return true; }, extend: function() { return this; } };
    }
  };
})();
"""


@dataclass(frozen=True)
class CorridorSpec:
    """Benchmark India corridor specification for live B2/W2 verification."""

    name: str
    start: Tuple[float, float]
    end: Tuple[float, float]
    routing_scale_m: int
    buffer_km: float


BENCHMARK_CORRIDORS: Tuple[CorridorSpec, ...] = (
    CorridorSpec(
        name="Kochi -> Tuticorin (Western Ghats)",
        start=(76.2673, 9.9312),
        end=(78.1348, 8.7642),
        routing_scale_m=1000,
        buffer_km=90.0,
    ),
    CorridorSpec(
        name="Bengaluru -> Mysuru (Cauvery Basin)",
        start=(77.5946, 12.9716),
        end=(76.6394, 12.2958),
        routing_scale_m=700,
        buffer_km=55.0,
    ),
    CorridorSpec(
        name="Pune -> Satara (Sahyadri Foothills)",
        start=(73.8567, 18.5204),
        end=(74.0183, 17.6805),
        routing_scale_m=600,
        buffer_km=46.0,
    ),
)


@dataclass(frozen=True)
class PresetObservation:
    """Observed metrics for one routing preset on a corridor."""

    preset: str
    forest_weight: float
    distance_km: float
    forest_crossed_ha: float
    protected_crossed_ha: float
    water_crossings: int
    mean_slope_deg: float
    impact_score: float
    extra_km_vs_fastest: float
    extra_pct_vs_fastest: float
    forest_saved_ha_vs_fastest: float
    forest_reduction_pct_vs_fastest: float


@dataclass(frozen=True)
class CorridorCalibrationResult:
    """Full live GEE B2 + W2 observation for one corridor."""

    name: str
    start: Tuple[float, float]
    end: Tuple[float, float]
    effective_scale_m: int
    grid_shape: Tuple[int, int]
    haversine_km: float
    knee_weight: float
    b2_detour_factor: float
    b2_pass: bool
    w2_pass: bool
    fastest: PresetObservation
    balanced: PresetObservation
    greenest: PresetObservation


def require_ee_project(env: Optional[Mapping[str, str]] = None) -> str:
    """Return configured ``EE_PROJECT`` or raise a clear ``RuntimeError``."""
    source = os.environ if env is None else env
    project = str(source.get("EE_PROJECT", "") or "").strip()
    if not project:
        raise RuntimeError(
            "EE_PROJECT environment variable is not set. "
            "Set EE_PROJECT (and configure Earth Engine OAuth or "
            "GOOGLE_APPLICATION_CREDENTIALS) before running `--mode live`, "
            "or run `--mode offline-check` for offline verification."
        )
    return project


def find_free_port(host: str = "127.0.0.1") -> int:
    """Bind an ephemeral TCP socket on ``host`` and return an available port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.listen(1)
        addr = sock.getsockname()
        return int(addr[1])


def find_browser_binary(
    explicit_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[Path]:
    """Locate a Chromium/Chrome/Edge executable on Windows, macOS, or Linux."""
    source = os.environ if env is None else env
    candidates: List[Path] = []

    if explicit_path:
        candidates.append(Path(explicit_path))

    for env_key in ("CHROME_BIN", "EDGE_BIN", "BROWSER_BIN"):
        val = str(source.get(env_key, "") or "").strip()
        if val:
            candidates.append(Path(val))

    for cmd_name in (
        "msedge",
        "chrome",
        "google-chrome",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
    ):
        found = shutil.which(cmd_name)
        if found:
            candidates.append(Path(found))

    local_app_data = str(source.get("LOCALAPPDATA", "") or "").strip()
    platform_paths = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
        Path("/usr/bin/microsoft-edge"),
    ]
    if local_app_data:
        platform_paths.extend(
            [
                Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(local_app_data) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ]
        )
    candidates.extend(platform_paths)

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def build_browser_launch_args(
    browser_path: Path,
    cdp_port: int,
    user_data_dir: Path,
    width: int = 1440,
    height: int = 900,
    no_proxy: bool = False,
) -> List[str]:
    """Construct headless browser CLI flags with remote debugging enabled."""
    args = [
        str(browser_path),
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--remote-allow-origins=*",
        "--proxy-bypass-list=127.0.0.1,localhost",
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={cdp_port}",
        f"--user-data-dir={user_data_dir}",
        f"--window-size={width},{height}",
        "about:blank",
    ]
    if no_proxy:
        args.insert(-1, "--no-proxy-server")
    return args


def build_route_automation_js(
    start: Sequence[float] = (76.2673, 9.9312),
    end: Sequence[float] = (78.1348, 8.7642),
) -> str:
    """Return JavaScript that opens `#route-tool`, sets endpoints, and submits `#route-form`."""
    start_lon, start_lat = float(start[0]), float(start[1])
    end_lon, end_lat = float(end[0]), float(end[1])
    return f"""
(() => {{
  const routeTool = document.getElementById('route-tool');
  const toggleBtn = document.getElementById('toggle-route');
  if (routeTool && routeTool.classList.contains('hidden') && toggleBtn) {{
    toggleBtn.click();
  }}
  if (typeof setStartPoint !== 'function' || typeof setEndPoint !== 'function') {{
    throw new Error('Route helpers setStartPoint/setEndPoint are unavailable.');
  }}
  setStartPoint({start_lat:.6f}, {start_lon:.6f}, '{start_lat:.5f}, {start_lon:.5f}');
  setEndPoint({end_lat:.6f}, {end_lon:.6f}, '{end_lat:.5f}, {end_lon:.5f}');
  if (typeof clearRouteError === 'function') clearRouteError();
  if (typeof updateGenerateButton === 'function') updateGenerateButton();

  const form = document.getElementById('route-form');
  const btn = document.getElementById('generate-route');
  if (!form || !btn) {{
    throw new Error('Missing #route-form or #generate-route.');
  }}
  if (btn.disabled) {{
    btn.disabled = false;
  }}
  if (typeof form.requestSubmit === 'function') {{
    form.requestSubmit(btn);
  }} else {{
    btn.click();
  }}
  return true;
}})()
"""


def _read_exact(sock: socket.socket, nbytes: int) -> bytes:
    """Read exactly ``nbytes`` from ``sock`` or raise ``EOFError``."""
    chunks: List[bytes] = []
    remaining = nbytes
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise EOFError("WebSocket connection closed unexpectedly.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _encode_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Encode a masked RFC 6455 client-to-server WebSocket frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length <= 0xFFFF:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    mask = os.urandom(4)
    header.extend(mask)
    masked = bytes(b ^ mask[idx % 4] for idx, b in enumerate(payload))
    return bytes(header) + masked


class CdpClient:
    """Minimal pure-stdlib RFC 6455 Chrome DevTools Protocol WebSocket client."""

    def __init__(
        self,
        ws_url: str,
        timeout: float = 30.0,
        event_handler: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> None:
        self.ws_url = ws_url
        self.timeout = timeout
        self.event_handler = event_handler
        self._sock: Optional[socket.socket] = None
        self._next_id = 1

    def __enter__(self) -> CdpClient:
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def connect(self) -> None:
        parsed = urllib.parse.urlparse(self.ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        resource = parsed.path or "/"
        if parsed.query:
            resource = f"{resource}?{parsed.query}"

        sock = socket.create_connection((host, port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {resource} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(handshake)

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise RuntimeError("CDP WebSocket handshake closed before response.")
            buf += chunk

        header_text = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        if "101" not in header_text.splitlines()[0]:
            sock.close()
            raise RuntimeError(f"CDP WebSocket handshake failed: {header_text}")

        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept not in header_text:
            sock.close()
            raise RuntimeError("CDP WebSocket Sec-WebSocket-Accept mismatch.")

        self._sock = sock

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.sendall(_encode_ws_frame(b"", opcode=0x8))
            except OSError:
                pass
            try:
                self._sock.close()
            finally:
                self._sock = None

    def _read_message(self) -> str:
        if self._sock is None:
            raise RuntimeError("CDP WebSocket is not connected.")
        fragments: List[bytes] = []
        while True:
            b1, b2 = _read_exact(self._sock, 2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", _read_exact(self._sock, 2))[0]
            elif length == 127:
                length = struct.unpack("!Q", _read_exact(self._sock, 8))[0]
            mask = _read_exact(self._sock, 4) if masked else b""
            payload = _read_exact(self._sock, length)
            if masked:
                payload = bytes(b ^ mask[idx % 4] for idx, b in enumerate(payload))

            if opcode == 0x8:
                raise EOFError("CDP WebSocket closed by browser.")
            if opcode == 0x9:
                self._sock.sendall(_encode_ws_frame(payload, opcode=0xA))
                continue
            if opcode == 0xA:
                continue

            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8")

    def pump_events(self, duration_s: float = 0.05) -> None:
        """Process any queued CDP events for up to ``duration_s`` seconds."""
        if self._sock is None:
            return
        prev_timeout = self._sock.gettimeout()
        self._sock.settimeout(duration_s)
        try:
            while True:
                raw = self._read_message()
                msg = json.loads(raw)
                if "method" in msg and self.event_handler is not None:
                    self.event_handler(str(msg["method"]), dict(msg.get("params") or {}))
        except (socket.timeout, TimeoutError):
            return
        finally:
            self._sock.settimeout(prev_timeout)

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send a CDP JSON-RPC command and wait for its matching response."""
        if self._sock is None:
            raise RuntimeError("CDP WebSocket is not connected.")
        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": req_id, "method": method, "params": params or {}}).encode(
            "utf-8"
        )
        self._sock.sendall(_encode_ws_frame(payload, opcode=0x1))

        while True:
            raw = self._read_message()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return dict(msg.get("result") or {})
            if "method" in msg and self.event_handler is not None:
                self.event_handler(str(msg["method"]), dict(msg.get("params") or {}))

    def evaluate(self, expression: str) -> Any:
        """Execute ``expression`` in the browser runtime and return its value."""
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"Browser JS exception: {res['exceptionDetails']}")
        result_obj = res.get("result") or {}
        return result_obj.get("value")


def _extract_preset_observation(entry: Mapping[str, Any]) -> PresetObservation:
    """Convert a ``compute_preset_routes`` entry dict into a ``PresetObservation``."""
    return PresetObservation(
        preset=str(entry["preset"]),
        forest_weight=float(entry.get("forestWeight", 0.0)),
        distance_km=float(entry["distanceKm"]),
        forest_crossed_ha=float(entry["forestCrossedHa"]),
        protected_crossed_ha=float(entry.get("protectedCrossedHa", 0.0)),
        water_crossings=int(entry.get("waterCrossings", 0)),
        mean_slope_deg=float(entry.get("meanSlopeDeg", 0.0)),
        impact_score=float(entry.get("impactScore", 0.0)),
        extra_km_vs_fastest=float(entry.get("extraKmVsFastest", 0.0)),
        extra_pct_vs_fastest=float(entry.get("extraPctVsFastest", 0.0)),
        forest_saved_ha_vs_fastest=float(entry.get("forestSavedHaVsFastest", 0.0)),
        forest_reduction_pct_vs_fastest=float(entry.get("forestReductionPctVsFastest", 0.0)),
    )


def evaluate_live_corridor(
    spec: CorridorSpec,
    year: int = 2024,
) -> CorridorCalibrationResult:
    """Run live GEE cost-grid export + local B2/W2 calibration for one corridor."""
    haversine_km = route_local.haversine_distance(
        spec.start[1], spec.start[0], spec.end[1], spec.end[0]
    )
    exported = metrics_hansen.export_cost_grid_for_routing(
        list(spec.start),
        list(spec.end),
        buffer_km=spec.buffer_km,
        year=year,
        infrastructure_type="road",
        routing_scale=spec.routing_scale_m,
        include_slope=True,
        include_components=True,
    )
    grid = route_local.create_cost_grid_from_gee(
        exported["cost_image"],
        exported["corridor_geometry"],
        scale=int(exported["scale"]),
        bounds=exported["bounds"],
    )
    res = route_local.compute_preset_routes(
        grid,
        list(spec.start),
        list(spec.end),
        infrastructure_type="road",
        auto_knee=True,
    )

    fastest = _extract_preset_observation(res["fastest"])
    balanced = _extract_preset_observation(res["balanced"])
    greenest = _extract_preset_observation(res["greenest"])

    detour_factor = fastest.distance_km / max(1e-6, haversine_km)
    b2_pass = 0.80 <= detour_factor <= 2.00
    w2_pass = (
        fastest.distance_km <= balanced.distance_km <= greenest.distance_km
        and greenest.forest_crossed_ha <= balanced.forest_crossed_ha <= fastest.forest_crossed_ha
    )

    return CorridorCalibrationResult(
        name=spec.name,
        start=spec.start,
        end=spec.end,
        effective_scale_m=int(exported["scale"]),
        grid_shape=(int(grid.height), int(grid.width)),
        haversine_km=round(haversine_km, 2),
        knee_weight=float(res["kneeWeight"]),
        b2_detour_factor=round(detour_factor, 3),
        b2_pass=b2_pass,
        w2_pass=w2_pass,
        fastest=fastest,
        balanced=balanced,
        greenest=greenest,
    )


def run_live_gee_calibration(ee_project: str) -> List[CorridorCalibrationResult]:
    """Initialize Earth Engine with ``ee_project`` and calibrate all 3 benchmark corridors."""
    import ee

    ee.Initialize(project=ee_project)
    return [evaluate_live_corridor(spec) for spec in BENCHMARK_CORRIDORS]


def format_live_calibration_section(
    results: Sequence[CorridorCalibrationResult],
    screenshot_rel_path: str = "docs/screenshots/after_kerala_tuticorin.png",
    timestamp_utc: Optional[str] = None,
) -> str:
    """Format a Markdown block summarizing live GEE B2/W2 runs without leaking secrets."""
    ts = timestamp_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines: List[str] = [
        LIVE_SECTION_START,
        "## 5. Live GEE Calibration Run (`B2`, `W2`, `R3`)",
        "",
        f"- **Timestamp (UTC):** `{ts}`",
        "- **CRS & Units:** `EPSG:4326` | Distances in `km` | Forest/protected areas in `ha`",
        "- **Datasets:** `UMD/hansen/global_forest_change_2025_v1_13`, "
        "`USGS/SRTMGL1_003`, `WCMC/WDPA/current/polygons`, `JRC/GSW1_4/GlobalSurfaceWater`",
        f"- **UI Route Comparison Screenshot:** `{screenshot_rel_path}`",
        "",
        "| Corridor | Scale / Grid | Haversine (km) | Preset (`forestWeight`) | "
        "Distance (km) | Detour vs Haversine | Forest Crossed (ha) | "
        "Forest Saved vs Fastest | Protected (ha) | Water Crossings | Mean Slope (deg) | Status |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for item in results:
        grid_label = f"`{item.effective_scale_m} m` (`{item.grid_shape[0]}x{item.grid_shape[1]}`)"
        for obs in (item.fastest, item.balanced, item.greenest):
            detour = obs.distance_km / max(1e-6, item.haversine_km)
            if obs.preset == "fastest":
                saved_text = "0.0% (baseline)"
            else:
                saved_text = (
                    f"{obs.forest_reduction_pct_vs_fastest:.1f}% "
                    f"(-{obs.forest_saved_ha_vs_fastest:.2f} ha)"
                )
            weight_note = (
                f"`{obs.preset}` (`{obs.forest_weight:.1f}` knee)"
                if obs.preset == "balanced"
                else f"`{obs.preset}` (`{obs.forest_weight:.1f}`)"
            )
            status = "PASS" if (item.b2_pass and item.w2_pass) else "CHECK"
            lines.append(
                f"| **{item.name}** | {grid_label} | `{item.haversine_km:.2f}` | "
                f"{weight_note} | `{obs.distance_km:.2f}` | `{detour:.3f}x` | "
                f"`{obs.forest_crossed_ha:.2f}` | {saved_text} | "
                f"`{obs.protected_crossed_ha:.2f}` | `{obs.water_crossings}` | "
                f"`{obs.mean_slope_deg:.2f}` | {status} |"
            )

    lines.append(LIVE_SECTION_END)
    return "\n".join(lines)


def merge_calibration_markdown(existing_md: str, live_section_md: str) -> str:
    """Insert or replace the delimited live GEE calibration section in ``existing_md``."""
    start_idx = existing_md.find(LIVE_SECTION_START)
    end_idx = existing_md.find(LIVE_SECTION_END)
    if start_idx != -1 and end_idx != -1 and end_idx >= start_idx:
        end_after = end_idx + len(LIVE_SECTION_END)
        prefix = existing_md[:start_idx].rstrip()
        suffix = existing_md[end_after:].lstrip()
        merged = f"{prefix}\n\n{live_section_md}"
        if suffix:
            merged = f"{merged}\n\n{suffix}"
        return merged.rstrip() + "\n"

    base = existing_md.rstrip()
    return f"{base}\n\n---\n\n{live_section_md}\n"


def update_calibration_markdown(
    doc_path: Path,
    results: Sequence[CorridorCalibrationResult],
    screenshot_rel_path: str = "docs/screenshots/after_kerala_tuticorin.png",
) -> None:
    """Update ``docs/calibration.md`` in place with live observed GEE numbers."""
    existing = doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""
    section = format_live_calibration_section(results, screenshot_rel_path=screenshot_rel_path)
    updated = merge_calibration_markdown(existing, section)
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc_path.write_text(updated, encoding="utf-8")


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _wait_for_http_ok(url: str, timeout: float = 30.0) -> None:
    """Poll ``url`` until HTTP 200 is returned or ``timeout`` expires."""
    deadline = time.monotonic() + timeout
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            with _DIRECT_OPENER.open(url, timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            last_err = exc
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for {url}: {last_err}")


def _wait_for_cdp_ws_url(cdp_port: int, timeout: float = 20.0) -> str:
    """Poll Chrome/Edge ``/json/list`` until a page target WebSocket URL is available."""
    deadline = time.monotonic() + timeout
    list_url = f"http://127.0.0.1:{cdp_port}/json/list"
    while time.monotonic() < deadline:
        try:
            with _DIRECT_OPENER.open(list_url, timeout=2.0) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
            for target in targets:
                if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                    return str(target["webSocketDebuggerUrl"])
        except (urllib.error.URLError, json.JSONDecodeError, OSError):
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for headless browser CDP endpoint on port {cdp_port}.")


def _build_offline_fetch_interceptor(client_holder: Dict[str, Optional[CdpClient]]) -> Callable[[str, Dict[str, Any]], None]:
    """Build a CDP ``Fetch.requestPaused`` handler for offline-check mode."""
    def _on_event(method: str, params: Dict[str, Any]) -> None:
        if method != "Fetch.requestPaused":
            return
        client = client_holder.get("client")
        if client is None:
            return
        request_id = str(params.get("requestId", ""))
        req = params.get("request") or {}
        url = str(req.get("url", ""))

        if "unpkg.com" in url and url.endswith(".js"):
            client.call(
                "Fetch.fulfillRequest",
                {
                    "requestId": request_id,
                    "responseCode": 200,
                    "responseHeaders": [
                        {"name": "Content-Type", "value": "application/javascript; charset=utf-8"}
                    ],
                    "body": base64.b64encode(_OFFLINE_LEAFLET_STUB_JS.encode("utf-8")).decode(
                        "ascii"
                    ),
                },
            )
            return

        if "unpkg.com" in url and url.endswith(".css"):
            client.call(
                "Fetch.fulfillRequest",
                {
                    "requestId": request_id,
                    "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "text/css"}],
                    "body": "",
                },
            )
            return

        if "tile.openstreetmap.fr" in url or "/tiles/" in url:
            client.call(
                "Fetch.fulfillRequest",
                {
                    "requestId": request_id,
                    "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "image/png"}],
                    "body": _TRANSPARENT_PNG_B64,
                },
            )
            return

        client.call("Fetch.continueRequest", {"requestId": request_id})

    return _on_event


def capture_route_comparison_screenshot(
    base_url: str,
    screenshot_path: Path,
    browser_path: Path,
    start: Sequence[float] = (76.2673, 9.9312),
    end: Sequence[float] = (78.1348, 8.7642),
    timeout: float = 180.0,
    offline_stub_external: bool = False,
) -> Dict[str, Any]:
    """Drive headless Chrome/Edge via CDP to compare routes and capture a PNG screenshot."""
    cdp_port = find_free_port("127.0.0.1")
    with tempfile.TemporaryDirectory(prefix="forestwatch_cdp_") as tmp_profile:
        launch_args = build_browser_launch_args(
            browser_path=browser_path,
            cdp_port=cdp_port,
            user_data_dir=Path(tmp_profile),
            no_proxy=offline_stub_external,
        )
        browser_proc = subprocess.Popen(
            launch_args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ws_url = _wait_for_cdp_ws_url(cdp_port, timeout=20.0)
            client_holder: Dict[str, Optional[CdpClient]] = {"client": None}
            event_handler = (
                _build_offline_fetch_interceptor(client_holder) if offline_stub_external else None
            )

            with CdpClient(ws_url, timeout=30.0, event_handler=event_handler) as cdp:
                client_holder["client"] = cdp
                cdp.call("Page.enable")
                cdp.call("Runtime.enable")
                if offline_stub_external:
                    cdp.call(
                        "Page.addScriptToEvaluateOnNewDocument",
                        {"source": _OFFLINE_LEAFLET_STUB_JS},
                    )
                    cdp.call(
                        "Fetch.enable",
                        {
                            "patterns": [
                                {"urlPattern": "*unpkg.com*"},
                                {"urlPattern": "*tile.openstreetmap.fr*"},
                                {"urlPattern": "*/tiles/*"},
                            ]
                        },
                    )

                cdp.call("Page.navigate", {"url": base_url})

                ready_deadline = time.monotonic() + 30.0
                while time.monotonic() < ready_deadline:
                    cdp.pump_events(0.1)
                    ready = cdp.evaluate(
                        "document.readyState === 'complete' && "
                        "typeof setStartPoint === 'function' && "
                        "typeof setEndPoint === 'function'"
                    )
                    if ready:
                        break
                else:
                    raise RuntimeError("Frontend did not finish initializing route tool handlers.")

                cdp.evaluate(build_route_automation_js(start=start, end=end))

                wait_deadline = time.monotonic() + timeout
                status: Optional[Dict[str, Any]] = None
                while time.monotonic() < wait_deadline:
                    cdp.pump_events(0.1)
                    status = cdp.evaluate(
                        """(() => {
                          const errEl = document.getElementById('route-error');
                          const errVisible = Boolean(errEl && !errEl.classList.contains('hidden') && errEl.textContent.trim());
                          const resultsEl = document.getElementById('route-results');
                          const resultsVisible = Boolean(resultsEl && !resultsEl.classList.contains('hidden'));
                          const canvas = document.getElementById('tradeoff-chart');
                          const hasChart = Boolean(canvas && canvas.width > 0 && canvas.height > 0);
                          return {
                            errVisible,
                            errText: errEl ? errEl.textContent.trim() : '',
                            resultsVisible,
                            hasChart,
                            chartWidth: canvas ? canvas.width : 0,
                            chartHeight: canvas ? canvas.height : 0
                          };
                        })()"""
                    )
                    if isinstance(status, dict):
                        if status.get("errVisible"):
                            raise RuntimeError(
                                f"UI displayed route error: {status.get('errText')}"
                            )
                        if status.get("resultsVisible") and status.get("hasChart"):
                            break
                    time.sleep(0.2)
                else:
                    raise RuntimeError(
                        "Timed out waiting for #route-results:not(.hidden) and #tradeoff-chart."
                    )

                time.sleep(0.3)
                shot = cdp.call("Page.captureScreenshot", {"format": "png"})
                png_bytes = base64.b64decode(str(shot["data"]))
                if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise RuntimeError("Captured screenshot is not a valid PNG image.")

                screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                screenshot_path.write_bytes(png_bytes)

                return {
                    "screenshotPath": str(screenshot_path),
                    "bytes": len(png_bytes),
                    "chartWidth": status.get("chartWidth") if isinstance(status, dict) else 0,
                    "chartHeight": status.get("chartHeight") if isinstance(status, dict) else 0,
                }
        finally:
            browser_proc.terminate()
            try:
                browser_proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                browser_proc.kill()


def build_mock_compare_payload(
    start: Sequence[float] = (76.2673, 9.9312),
    end: Sequence[float] = (78.1348, 8.7642),
    infrastructure_type: str = "road",
) -> Dict[str, Any]:
    """Return a deterministic ``/api/route/compare`` payload for offline-check verification."""
    s_lon, s_lat = float(start[0]), float(start[1])
    e_lon, e_lat = float(end[0]), float(end[1])
    mid_lon = (s_lon + e_lon) / 2.0
    mid_lat = (s_lat + e_lat) / 2.0

    def _entry(
        preset: str,
        label: str,
        dist_km: float,
        forest_ha: float,
        slope_deg: float,
        lat_offset: float,
        extra_km: float,
        extra_pct: float,
        saved_ha: float,
        red_pct: float,
    ) -> Dict[str, Any]:
        return {
            "preset": preset,
            "label": label,
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [s_lon, s_lat],
                    [round(mid_lon, 4), round(mid_lat + lat_offset, 4)],
                    [e_lon, e_lat],
                ],
            },
            "distanceKm": dist_km,
            "forestCrossedHa": forest_ha,
            "protectedCrossedHa": 0.0,
            "waterCrossings": 1,
            "meanSlopeDeg": slope_deg,
            "slopePenalty": round(slope_deg * 0.4, 2),
            "impactScore": round((forest_ha + 5.0 + slope_deg * 0.4) / dist_km, 3),
            "impactComponents": {
                "forestHa": forest_ha,
                "protectedHa": 0.0,
                "waterCrossings": 1,
                "meanSlopeDeg": slope_deg,
                "slopePenalty": round(slope_deg * 0.4, 2),
                "distanceKm": dist_km,
                "weights": {
                    "forest": 1.0,
                    "protected": 2.0,
                    "waterCrossing": 5.0,
                    "slope": 1.0,
                },
                "formula": "(forestHa + 2*protectedHa + 5*waterCrossings + slopePenalty) / distanceKm",
            },
            "forestSegments": {"type": "FeatureCollection", "features": []},
            "extraKmVsFastest": extra_km,
            "extraPctVsFastest": extra_pct,
            "forestSavedHaVsFastest": saved_ha,
            "forestReductionPctVsFastest": red_pct,
        }

    fastest = _entry(
        "fastest",
        "Fastest (Terrain Only)",
        258.0,
        1386.0,
        2.2,
        0.05,
        0.0,
        0.0,
        0.0,
        0.0,
    )
    balanced = _entry(
        "balanced",
        "Balanced (Recommended)",
        286.1,
        72.0,
        2.0,
        0.22,
        28.1,
        10.9,
        1314.0,
        94.8,
    )
    greenest = _entry(
        "greenest",
        "Greenest (Forest Avoidance)",
        318.5,
        0.0,
        16.4,
        0.40,
        60.5,
        23.4,
        1386.0,
        100.0,
    )

    def _summary(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "label": item["label"],
            "distanceKm": item["distanceKm"],
            "forestCrossedHa": item["forestCrossedHa"],
            "impactScore": item["impactScore"],
            "protectedCrossedHa": item["protectedCrossedHa"],
            "waterCrossings": item["waterCrossings"],
            "meanSlopeDeg": item["meanSlopeDeg"],
        }

    return {
        "fastest": fastest,
        "balanced": balanced,
        "greenest": greenest,
        "comparison": {
            "fastest": _summary(fastest),
            "balanced": _summary(balanced),
            "greenest": _summary(greenest),
            "savings": {
                "balancedVsFastest": {
                    "extraKm": 28.1,
                    "extraPct": 10.9,
                    "forestSavedHa": 1314.0,
                    "forestReductionPct": 94.8,
                },
                "greenestVsFastest": {
                    "extraKm": 60.5,
                    "extraPct": 23.4,
                    "forestSavedHa": 1386.0,
                    "forestReductionPct": 100.0,
                },
            },
        },
        "kneeWeight": 0.5,
        "tradeoffSweep": [
            {"weight": 0.0, "distance_km": 258.0, "forest_ha": 1386.0},
            {"weight": 0.5, "distance_km": 286.1, "forest_ha": 72.0},
            {"weight": 2.5, "distance_km": 286.2, "forest_ha": 72.0},
            {"weight": 10.0, "distance_km": 318.5, "forest_ha": 0.0},
        ],
        "infrastructureType": infrastructure_type,
        "presetMetadata": {
            k: {
                "label": v["label"],
                "forestWeight": v["forest_weight"],
                "ignoreEcology": v["ignore_ecology"],
            }
            for k, v in route_local.ROUTE_PRESETS.items()
        },
        "method": "offline_mock_compare",
    }


@contextmanager
def _noop_capture_signals() -> Iterator[None]:
    """No-op signal capture context manager for running uvicorn in a worker thread."""
    yield


def _post_json(url: str, payload: Dict[str, Any], timeout: float = 15.0) -> Tuple[int, Dict[str, Any]]:
    """Send a JSON POST request using stdlib ``urllib.request`` and parse JSON response."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise RuntimeError(f"Expected JSON object from {url}, got {type(data).__name__}")
        return int(resp.status), data


def run_offline_check(
    host: str = "127.0.0.1",
    explicit_browser: Optional[str] = None,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """Verify CLI/report formatting, mocked FastAPI compare, and CDP wiring offline.

    Executes zero GEE calls and writes nothing to ``docs/calibration.md`` or
    ``docs/screenshots/``. Any temporary screenshot is created inside a
    ``tempfile.TemporaryDirectory`` and removed before returning.
    """
    from unittest.mock import patch
    import uvicorn

    backend_main: Any = importlib.import_module("webmap.backend.main")

    mock_payload = build_mock_compare_payload()
    empty_states = b'{"type":"FeatureCollection","features":[]}'
    empty_states_gz = gzip.compress(empty_states)

    # 1. Verify report formatting & non-destructive markdown merge in memory
    sample_results = [
        CorridorCalibrationResult(
            name=BENCHMARK_CORRIDORS[0].name,
            start=BENCHMARK_CORRIDORS[0].start,
            end=BENCHMARK_CORRIDORS[0].end,
            effective_scale_m=1000,
            grid_shape=(310, 385),
            haversine_km=242.53,
            knee_weight=0.5,
            b2_detour_factor=1.064,
            b2_pass=True,
            w2_pass=True,
            fastest=_extract_preset_observation(
                {**mock_payload["fastest"], "forestWeight": 0.0}
            ),
            balanced=_extract_preset_observation(
                {**mock_payload["balanced"], "forestWeight": 0.5}
            ),
            greenest=_extract_preset_observation(
                {**mock_payload["greenest"], "forestWeight": 10.0}
            ),
        )
    ]
    formatted_md = format_live_calibration_section(sample_results)
    merged_md = merge_calibration_markdown("# Calibration\n\nExisting offline text.", formatted_md)
    if LIVE_SECTION_START not in merged_md or LIVE_SECTION_END not in merged_md:
        raise RuntimeError("Markdown merge failed to include live calibration delimiters.")

    # 2. Verify browser/port detection + automation JS DOM targets
    browser_path = find_browser_binary(explicit_path=explicit_browser)
    port = find_free_port(host)
    js_payload = build_route_automation_js()
    for required_dom_id in ("route-tool", "toggle-route", "route-form", "generate-route"):
        if required_dom_id not in js_payload:
            raise RuntimeError(f"Automation JS missing expected DOM ID: {required_dom_id}")

    # 3. Start local uvicorn with mocked GEE/DB + verify HTTP /api/route/compare + CDP screenshot
    config = uvicorn.Config(
        backend_main.app,
        host=host,
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    setattr(server, "capture_signals", _noop_capture_signals)

    cdp_smoke: Dict[str, Any] = {"executed": False, "reason": "No Chromium/Edge binary found"}
    with (
        patch.object(backend_main, "_compute_route_compare_sync", return_value=mock_payload),
        patch.object(
            backend_main,
            "_load_states_geojson_payloads_sync",
            return_value=(empty_states, empty_states_gz),
        ),
    ):
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            base_url = f"http://{host}:{port}"
            _wait_for_http_ok(f"{base_url}/health", timeout=15.0)

            status_code, data = _post_json(
                f"{base_url}/api/route/compare",
                {
                    "start": [76.2673, 9.9312],
                    "end": [78.1348, 8.7642],
                    "infrastructure_type": "road",
                    "buffer_km": 20,
                    "routing_scale": 100,
                    "auto_knee": True,
                },
            )
            if status_code != 200:
                raise RuntimeError(f"Mocked /api/route/compare failed: {status_code}")
            for key in ("fastest", "balanced", "greenest", "tradeoffSweep", "kneeWeight"):
                if key not in data:
                    raise RuntimeError(f"Mocked /api/route/compare missing key: {key}")

            if browser_path is not None:
                with tempfile.TemporaryDirectory(prefix="forestwatch_offline_shot_") as tmp_dir:
                    temp_png = Path(tmp_dir) / "offline_smoke.png"
                    shot_meta = capture_route_comparison_screenshot(
                        base_url=f"{base_url}/",
                        screenshot_path=temp_png,
                        browser_path=browser_path,
                        timeout=timeout,
                        offline_stub_external=True,
                    )
                    cdp_smoke = {
                        "executed": True,
                        "browser": str(browser_path),
                        "bytes": shot_meta["bytes"],
                        "chartWidth": shot_meta["chartWidth"],
                        "chartHeight": shot_meta["chartHeight"],
                        "tempCleanedUp": True,
                    }
        finally:
            server.should_exit = True
            thread.join(timeout=10.0)

    return {
        "mode": "offline-check",
        "eeProjectUsed": False,
        "docsMutated": False,
        "portAllocated": port,
        "browserDetected": str(browser_path) if browser_path else None,
        "cdpSmoke": cdp_smoke,
    }


def run_live(
    host: str = "127.0.0.1",
    port: int = 0,
    screenshot_path: Path = DEFAULT_SCREENSHOT_PATH,
    calibration_doc: Path = DEFAULT_CALIBRATION_DOC,
    skip_docs_update: bool = False,
    explicit_browser: Optional[str] = None,
    timeout: float = 180.0,
) -> Dict[str, Any]:
    """Execute live GEE B2/W2 calibration, update calibration.md, and capture R3 screenshot."""
    ee_project = require_ee_project()
    browser_path = find_browser_binary(explicit_path=explicit_browser)
    if browser_path is None:
        raise RuntimeError(
            "No Chrome/Chromium/Edge browser binary found. "
            "Install Chrome or Edge, or pass `--browser /path/to/browser`."
        )

    calibration_results = run_live_gee_calibration(ee_project)

    try:
        rel_shot = screenshot_path.resolve().relative_to(ROOT_DIR.resolve()).as_posix()
    except ValueError:
        rel_shot = str(screenshot_path)

    if not skip_docs_update:
        update_calibration_markdown(
            calibration_doc,
            calibration_results,
            screenshot_rel_path=rel_shot,
        )

    listen_port = port if port > 0 else find_free_port(host)
    env = os.environ.copy()
    env["EE_PROJECT"] = ee_project

    server_proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "webmap.backend.main:app",
            "--host",
            host,
            "--port",
            str(listen_port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        base_url = f"http://{host}:{listen_port}"
        _wait_for_http_ok(f"{base_url}/health", timeout=30.0)
        shot_meta = capture_route_comparison_screenshot(
            base_url=f"{base_url}/",
            screenshot_path=screenshot_path,
            browser_path=browser_path,
            timeout=timeout,
            offline_stub_external=False,
        )
    finally:
        server_proc.terminate()
        try:
            server_proc.wait(timeout=10.0)
        except subprocess.TimeoutExpired:
            server_proc.kill()

    return {
        "mode": "live",
        "corridorsChecked": len(calibration_results),
        "allB2Pass": all(r.b2_pass for r in calibration_results),
        "allW2Pass": all(r.w2_pass for r in calibration_results),
        "calibrationDocUpdated": not skip_docs_update,
        "screenshot": shot_meta,
    }


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for the live GEE calibration and screenshot runner."""
    parser = argparse.ArgumentParser(
        description=(
            "ForestWatch B2/W2/R3 verification runner: runs live GEE corridor calibration "
            "+ headless CDP screenshot capture (--mode live), or offline wiring checks "
            "(--mode offline-check)."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("live", "offline-check"),
        default="offline-check",
        help="Execution mode (default: offline-check).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Localhost bind address for uvicorn (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Uvicorn port (0 = auto-select ephemeral port).",
    )
    parser.add_argument(
        "--output-screenshot",
        type=Path,
        default=DEFAULT_SCREENSHOT_PATH,
        help="Target screenshot path in --mode live.",
    )
    parser.add_argument(
        "--calibration-doc",
        type=Path,
        default=DEFAULT_CALIBRATION_DOC,
        help="Calibration markdown path updated in --mode live.",
    )
    parser.add_argument(
        "--browser",
        default=None,
        help="Optional explicit path to Chrome/Chromium/Edge binary.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Timeout (seconds) waiting for route comparison rendering.",
    )
    parser.add_argument(
        "--skip-docs-update",
        action="store_true",
        help="Skip updating docs/calibration.md in --mode live.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint."""
    args = parse_args(argv)
    try:
        if args.mode == "offline-check":
            summary = run_offline_check(
                host=args.host,
                explicit_browser=args.browser,
                timeout=min(args.timeout, 45.0),
            )
        else:
            summary = run_live(
                host=args.host,
                port=args.port,
                screenshot_path=args.output_screenshot,
                calibration_doc=args.calibration_doc,
                skip_docs_update=bool(args.skip_docs_update),
                explicit_browser=args.browser,
                timeout=args.timeout,
            )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
