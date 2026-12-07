"""Offline unit tests for `scripts/verify_live_gee_and_screenshots.py` and repo hygiene."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import route_local  # noqa: E402
import verify_live_gee_and_screenshots as runner  # noqa: E402


class TestVerifyLiveHarness(unittest.TestCase):
    """Offline tests for CLI, EE_PROJECT guards, markdown reports, and compare checks."""

    def test_cli_parsing_defaults_and_live_flags(self) -> None:
        default_args = runner.parse_args([])
        self.assertEqual(default_args.mode, "offline-check")
        self.assertEqual(default_args.host, "127.0.0.1")
        self.assertEqual(default_args.port, 0)
        self.assertFalse(default_args.skip_docs_update)
        self.assertEqual(default_args.output_screenshot, runner.DEFAULT_SCREENSHOT_PATH)
        self.assertEqual(default_args.calibration_doc, runner.DEFAULT_CALIBRATION_DOC)

        live_args = runner.parse_args(
            [
                "--mode",
                "live",
                "--host",
                "127.0.0.1",
                "--port",
                "8123",
                "--output-screenshot",
                "tmp/shot.png",
                "--calibration-doc",
                "tmp/cal.md",
                "--browser",
                "/usr/bin/chromium",
                "--timeout",
                "90",
                "--skip-docs-update",
            ]
        )
        self.assertEqual(live_args.mode, "live")
        self.assertEqual(live_args.port, 8123)
        self.assertEqual(live_args.output_screenshot, Path("tmp/shot.png"))
        self.assertEqual(live_args.calibration_doc, Path("tmp/cal.md"))
        self.assertEqual(live_args.browser, "/usr/bin/chromium")
        self.assertEqual(live_args.timeout, 90.0)
        self.assertTrue(live_args.skip_docs_update)

        with self.assertRaises(SystemExit):
            runner.parse_args(["--mode", "invalid-mode"])

    def test_require_ee_project_guard_in_live_mode(self) -> None:
        with self.assertRaises(RuntimeError) as empty_ctx:
            runner.require_ee_project({})
        self.assertIn("EE_PROJECT", str(empty_ctx.exception))

        with self.assertRaises(RuntimeError):
            runner.require_ee_project({"EE_PROJECT": "   "})

        self.assertEqual(
            runner.require_ee_project({"EE_PROJECT": "  demo-project  "}),
            "demo-project",
        )

        cleaned_env = {k: v for k, v in os.environ.items() if k != "EE_PROJECT"}
        with (
            patch.dict(os.environ, cleaned_env, clear=True),
            patch.object(runner, "run_live_gee_calibration") as mock_live_cal,
        ):
            rc = runner.main(["--mode", "live"])
        self.assertEqual(rc, 1)
        mock_live_cal.assert_not_called()

    def test_report_markdown_generation_and_idempotent_merge(self) -> None:
        payload = runner.build_mock_compare_payload()
        sample = runner.CorridorCalibrationResult(
            name="Kochi -> Tuticorin (Western Ghats)",
            start=(76.2673, 9.9312),
            end=(78.1348, 8.7642),
            effective_scale_m=1000,
            grid_shape=(310, 385),
            haversine_km=242.53,
            knee_weight=0.5,
            b2_detour_factor=1.064,
            b2_pass=True,
            w2_pass=True,
            fastest=runner._extract_preset_observation(
                {**payload["fastest"], "forestWeight": 0.0}
            ),
            balanced=runner._extract_preset_observation(
                {**payload["balanced"], "forestWeight": 0.5}
            ),
            greenest=runner._extract_preset_observation(
                {**payload["greenest"], "forestWeight": 10.0}
            ),
        )

        section = runner.format_live_calibration_section(
            [sample],
            screenshot_rel_path="docs/screenshots/after_kerala_tuticorin.png",
            timestamp_utc="2026-12-07T08:00:00Z",
        )
        self.assertIn(runner.LIVE_SECTION_START, section)
        self.assertIn(runner.LIVE_SECTION_END, section)
        self.assertIn("EPSG:4326", section)
        self.assertIn("2026-12-07T08:00:00Z", section)
        self.assertIn("Kochi -> Tuticorin (Western Ghats)", section)
        self.assertIn("`fastest` (`0.0`)", section)
        self.assertIn("`balanced` (`0.5` knee)", section)
        self.assertIn("`greenest` (`10.0`)", section)
        self.assertIn("docs/screenshots/after_kerala_tuticorin.png", section)

        base_doc = "# ForestWatch Calibration\n\nOffline synthetic fixture numbers.\n"
        first_merge = runner.merge_calibration_markdown(base_doc, section)
        self.assertIn("Offline synthetic fixture numbers.", first_merge)
        self.assertEqual(first_merge.count(runner.LIVE_SECTION_START), 1)

        updated_section = runner.format_live_calibration_section(
            [sample],
            timestamp_utc="2026-12-08T09:00:00Z",
        )
        second_merge = runner.merge_calibration_markdown(first_merge, updated_section)
        self.assertEqual(second_merge.count(runner.LIVE_SECTION_START), 1)
        self.assertNotIn("2026-12-07T08:00:00Z", second_merge)
        self.assertIn("2026-12-08T09:00:00Z", second_merge)

        with tempfile.TemporaryDirectory() as tmp_dir:
            doc_file = Path(tmp_dir) / "calibration.md"
            doc_file.write_text(base_doc, encoding="utf-8")
            runner.update_calibration_markdown(doc_file, [sample])
            written = doc_file.read_text(encoding="utf-8")
            self.assertIn("Offline synthetic fixture numbers.", written)
            self.assertIn(runner.LIVE_SECTION_START, written)

    def test_zero_live_claims_without_ee_project_and_notebook_hygiene(self) -> None:
        cal_text = (ROOT_DIR / "docs" / "calibration.md").read_text(encoding="utf-8")
        self.assertIn("offline synthetic", cal_text.lower())
        if not os.environ.get("EE_PROJECT"):
            self.assertNotIn(runner.LIVE_SECTION_START, cal_text)

        for nb_name in ("00_gee_check.ipynb", "00_gee_check_output.ipynb"):
            nb_path = ROOT_DIR / "notebooks" / nb_name
            raw = nb_path.read_text(encoding="utf-8")
            self.assertNotRegex(raw, r"satellitedata-\d+")
            parsed = json.loads(raw)
            self.assertEqual(parsed["nbformat"], 4)
            first_code_src = "".join(parsed["cells"][1]["source"])
            self.assertIn("os.environ.get('EE_PROJECT')", first_code_src)
            self.assertIn("RuntimeError", first_code_src)

    def test_browser_port_detection_and_cdp_helpers(self) -> None:
        port = runner.find_free_port("127.0.0.1")
        self.assertGreater(port, 0)
        self.assertLessEqual(port, 65535)

        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_browser = Path(tmp_dir) / "chrome"
            fake_browser.write_text("", encoding="utf-8")
            self.assertEqual(
                runner.find_browser_binary(explicit_path=str(fake_browser)),
                fake_browser,
            )
            self.assertEqual(
                runner.find_browser_binary(env={"CHROME_BIN": str(fake_browser)}),
                fake_browser,
            )

            launch_args = runner.build_browser_launch_args(
                browser_path=fake_browser,
                cdp_port=9222,
                user_data_dir=Path(tmp_dir),
                no_proxy=True,
            )
            self.assertIn("--headless=new", launch_args)
            self.assertIn("--remote-debugging-port=9222", launch_args)
            self.assertIn("--proxy-bypass-list=127.0.0.1,localhost", launch_args)
            self.assertIn("--no-proxy-server", launch_args)

        js = runner.build_route_automation_js()
        for token in (
            "route-tool",
            "toggle-route",
            "route-form",
            "generate-route",
            "9.931200",
            "76.267300",
            "8.764200",
            "78.134800",
        ):
            self.assertIn(token, js)

        frame = runner._encode_ws_frame(b"hello", opcode=0x1)
        self.assertEqual(frame[0], 0x81)
        self.assertEqual(frame[1], 0x80 | 5)
        mask = frame[2:6]
        unmasked = bytes(b ^ mask[idx % 4] for idx, b in enumerate(frame[6:]))
        self.assertEqual(unmasked, b"hello")

        large_payload = b"x" * 200
        large_frame = runner._encode_ws_frame(large_payload, opcode=0x1)
        self.assertEqual(large_frame[1], 0x80 | 126)
        self.assertEqual(struct.unpack("!H", large_frame[2:4])[0], 200)

    def test_mock_compare_payload_and_offline_check_no_docs_mutation(self) -> None:
        payload = runner.build_mock_compare_payload()
        self.assertLess(payload["fastest"]["distanceKm"], payload["balanced"]["distanceKm"])
        self.assertLess(payload["balanced"]["distanceKm"], payload["greenest"]["distanceKm"])
        self.assertGreater(
            payload["fastest"]["forestCrossedHa"], payload["balanced"]["forestCrossedHa"]
        )
        self.assertGreater(
            payload["balanced"]["forestCrossedHa"], payload["greenest"]["forestCrossedHa"]
        )
        self.assertGreaterEqual(len(payload["tradeoffSweep"]), 3)

        cal_doc_path = ROOT_DIR / "docs" / "calibration.md"
        cal_before = cal_doc_path.read_text(encoding="utf-8")
        shot_existed_before = runner.DEFAULT_SCREENSHOT_PATH.exists()

        with (
            patch.object(
                runner,
                "find_browser_binary",
                return_value=Path("/fake/chromium"),
            ),
            patch.object(
                runner,
                "capture_route_comparison_screenshot",
                return_value={
                    "screenshotPath": "temp",
                    "bytes": 1234,
                    "chartWidth": 350,
                    "chartHeight": 200,
                },
            ) as mock_shot,
        ):
            summary = runner.run_offline_check()

        self.assertEqual(summary["mode"], "offline-check")
        self.assertFalse(summary["eeProjectUsed"])
        self.assertFalse(summary["docsMutated"])
        self.assertTrue(summary["cdpSmoke"]["executed"])
        self.assertEqual(summary["cdpSmoke"]["bytes"], 1234)
        self.assertTrue(mock_shot.called)
        called_shot_path = mock_shot.call_args.kwargs["screenshot_path"]
        self.assertNotEqual(called_shot_path, runner.DEFAULT_SCREENSHOT_PATH)
        self.assertNotIn("docs", called_shot_path.parts)

        self.assertEqual(cal_doc_path.read_text(encoding="utf-8"), cal_before)
        if not shot_existed_before:
            self.assertFalse(runner.DEFAULT_SCREENSHOT_PATH.exists())

    def test_evaluate_live_corridor_with_mocked_gee_exports(self) -> None:
        spec = runner.CorridorSpec(
            name="Mock Corridor",
            start=(76.0, 10.0),
            end=(76.3, 10.0),
            routing_scale_m=1000,
            buffer_km=15.0,
        )
        h, w = 25, 40
        transform = [0.01, 0.0, 75.95, 0.0, -0.01, 10.125]
        slope = np.full((h, w), 3.0, dtype=np.float32)
        forest = np.zeros((h, w), dtype=np.float32)
        forest[10:15, 10:30] = 60.0
        water = np.zeros((h, w), dtype=np.float32)
        total = (1.0 + forest + (slope / 45.0) * 20.0).astype(np.float32)
        grid = route_local.CostGrid(
            data=total,
            transform=transform,
            crs="EPSG:4326",
            slope_data=slope,
            forest_data=forest,
            water_data=water,
        )

        with (
            patch.object(
                runner.metrics_hansen,
                "export_cost_grid_for_routing",
                return_value={
                    "cost_image": object(),
                    "corridor_geometry": object(),
                    "scale": 1000,
                    "bounds": [75.95, 9.875, 76.35, 10.125],
                },
            ),
            patch.object(runner.route_local, "create_cost_grid_from_gee", return_value=grid),
        ):
            res = runner.evaluate_live_corridor(spec)

        self.assertEqual(res.name, "Mock Corridor")
        self.assertTrue(res.b2_pass)
        self.assertTrue(res.w2_pass)
        self.assertLessEqual(res.fastest.distance_km, res.greenest.distance_km)
        self.assertGreaterEqual(
            res.fastest.forest_crossed_ha, res.greenest.forest_crossed_ha
        )


if __name__ == "__main__":
    unittest.main()
