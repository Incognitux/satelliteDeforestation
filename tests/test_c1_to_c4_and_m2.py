"""Unit tests for C1-C4, M2, tile_server/cache.py, and CLI --dry-run scripts."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import accuracy_assessment  # noqa: E402
import change_detection  # noqa: E402
import compliance  # noqa: E402
import impact  # noqa: E402
from tests.ee_mock import MockEEModule, MockFeatureCollection  # noqa: E402
from tile_server.cache import TTLCache, TileServerCache  # noqa: E402


class TestChangeDetection(unittest.TestCase):
    """Tests for scripts/change_detection.py (Task C1)."""

    def test_detect_forest_change_and_linear_cap(self) -> None:
        def _reduce_region(bands, _geom):
            return {b: 12.5 for b in bands}

        mock_ee = MockEEModule(reduce_region_fn=_reduce_region)
        geom = {
            "type": "Polygon",
            "coordinates": [[[77.1, 20.1], [77.2, 20.1], [77.2, 20.2], [77.1, 20.2], [77.1, 20.1]]],
        }
        with patch.object(change_detection, "ee", mock_ee):
            res = change_detection.detect_forest_change(geom, year_before=2019, year_after=2024)

        self.assertEqual(res["areaUnit"], "ha")
        self.assertEqual(res["crs"], "EPSG:4326")
        self.assertEqual(res["resolutionM"], 30)
        self.assertAlmostEqual(res["clearingAreaHa"], 12.5)
        self.assertLessEqual(res["linearClearingHa"], res["clearingAreaHa"])
        self.assertGreaterEqual(res["patchCount"], 1)
        self.assertIn("not tree counts", res["note"].lower())
        self.assertEqual(res["datasets"]["optical"], "COPERNICUS/S2_SR_HARMONIZED")
        self.assertEqual(res["datasets"]["forestLoss"], "UMD/hansen/global_forest_change_2025_v1_13")

    def test_invalid_years_rejected(self) -> None:
        mock_ee = MockEEModule()
        geom = {"type": "Point", "coordinates": [77.5, 20.5]}
        with patch.object(change_detection, "ee", mock_ee):
            with self.assertRaises(ValueError):
                change_detection.build_change_mask_image(geom, year_before=2024, year_after=2020)
            with self.assertRaises(ValueError):
                change_detection.build_change_mask_image(geom, year_before=2010, year_after=2020)
            with self.assertRaises(ValueError):
                change_detection.build_change_mask_image(geom, year_before=2019, year_after=2025)
            with self.assertRaises(ValueError):
                change_detection.build_change_mask_image(geom, tree_cover_threshold=150)
            with self.assertRaises(ValueError):
                change_detection.detect_forest_change(geom, scale=0)
            with self.assertRaises(ValueError):
                change_detection.detect_forest_change(geom, max_features=0)


class TestCompliance(unittest.TestCase):
    """Tests for scripts/compliance.py (Task C2)."""

    def test_approved_boundary_vs_buffer_fallback_and_disclaimer(self) -> None:
        mock_ee = MockEEModule()
        alignment = {"type": "LineString", "coordinates": [[77.1, 20.1], [77.2, 20.2]]}
        clearings = {
            "type": "Polygon",
            "coordinates": [[[77.1, 20.1], [77.15, 20.1], [77.15, 20.15], [77.1, 20.15], [77.1, 20.1]]],
        }
        approved = {
            "type": "Polygon",
            "coordinates": [[[77.05, 20.05], [77.25, 20.05], [77.25, 20.25], [77.05, 20.25], [77.05, 20.05]]],
        }

        with patch.object(compliance, "ee", mock_ee):
            res_approved = compliance.check_boundary_compliance(
                clearings_image_or_geom=clearings,
                alignment_or_aoi=alignment,
                approved_boundary=approved,
            )
            res_fallback = compliance.check_boundary_compliance(
                clearings_image_or_geom=clearings,
                alignment_or_aoi=alignment,
                approved_boundary=None,
                buffer_width_m=1500.0,
            )

        self.assertEqual(res_approved["boundarySource"], "approved_boundary")
        self.assertIsNone(res_approved["bufferWidthM"])
        self.assertEqual(res_fallback["boundarySource"], "buffer_fallback")
        self.assertEqual(res_fallback["bufferWidthM"], 1500.0)

        for res in (res_approved, res_fallback):
            self.assertEqual(res["areaUnit"], "ha")
            self.assertEqual(res["crs"], "EPSG:4326")
            disclaimer = res["disclaimer"].lower()
            self.assertIn("evidence for field and regulatory review", disclaimer)
            self.assertIn("not a legal finding", disclaimer)
            self.assertIn("not tree counts", disclaimer)
            # Never claim tree counts as an output metric
            self.assertNotIn("treeCount", res)

    def test_raster_clearing_input_and_invalid_buffer(self) -> None:
        def _reduce_region(_bands, _geom):
            return {"total": 25.0, "inside": 15.0, "outside": 10.0}

        mock_ee = MockEEModule(reduce_region_fn=_reduce_region)
        alignment = {"type": "LineString", "coordinates": [[77.1, 20.1], [77.2, 20.2]]}
        img = mock_ee.Image("clearing")
        with patch.object(compliance, "ee", mock_ee):
            res = compliance.check_boundary_compliance(
                clearings_image_or_geom=img,
                alignment_or_aoi=alignment,
                approved_boundary=None,
            )
            with self.assertRaises(ValueError):
                compliance.check_boundary_compliance(img, alignment, buffer_width_m=-10.0)
            with self.assertRaises(ValueError):
                compliance.check_boundary_compliance(img, alignment, buffer_width_m=60000.0)
            with self.assertRaises(ValueError):
                compliance.check_boundary_compliance(img, alignment, scale=0)
            oob_alignment = {"type": "LineString", "coordinates": [[10.0, 20.0], [10.5, 20.5]]}
            with self.assertRaises(ValueError):
                compliance.check_boundary_compliance(img, oob_alignment)

        self.assertEqual(res["complianceStatus"], "outside_boundary_flagged_for_review")
        self.assertAlmostEqual(res["outsidePct"], 40.0)


class TestImpact(unittest.TestCase):
    """Tests for scripts/impact.py (Task C3)."""

    def test_assess_ecological_impact_fragmentation_and_risk_score(self) -> None:
        def _reduce_region(bands, _geom):
            if "loss_between" in bands:
                return {"loss_between": 35.0}
            if "forest" in bands:
                return {"forest": 200.0}
            if "labels" in bands:
                # Could be countDistinctNonNull or sum depending on op, provide value
                return {"labels": 5}
            return {"constant": 12.0}

        def _fc_factory(source):
            if source == impact.WDPA_DATASET:
                return MockFeatureCollection(array_overrides={"NAME": ["Bandipur National Park"]})
            if source == impact.ECOREGIONS_DATASET:
                return MockFeatureCollection(array_overrides={"ECO_NAME": ["South Deccan Plateau Dry Deciduous"]})
            return None

        mock_ee = MockEEModule(reduce_region_fn=_reduce_region, fc_factory=_fc_factory)
        with patch.object(impact, "ee", mock_ee):
            res = impact.assess_ecological_impact(
                aoi_geometry=None,
                route_coords=[[76.5, 11.6], [76.7, 11.7]],
                year_before=2019,
                year_after=2024,
            )

        self.assertEqual(res["protectedAreasCrossed"], ["Bandipur National Park"])
        self.assertEqual(res["ecoregionsCrossed"], ["South Deccan Plateau Dry Deciduous"])
        self.assertGreaterEqual(res["ecologicalRiskScore"], 0.0)
        self.assertLessEqual(res["ecologicalRiskScore"], 100.0)
        self.assertIn(res["riskLevel"], {"low", "moderate", "high", "critical"})
        self.assertIn("not tree counts", res["note"].lower())

        score, level, breakdown = impact._compute_ecological_risk_score(
            forest_before_ha=100.0,
            forest_lost_ha=40.0,
            patches_created=6,
            mean_patch_before_ha=25.0,
            mean_patch_delta_ha=-10.0,
            protected_areas_count=2,
            protected_overlap_ha=50.0,
            ecoregions_count=2,
        )
        self.assertGreater(score, 50.0)
        self.assertIn(level, {"high", "critical"})
        self.assertEqual(set(breakdown.keys()), {
            "forestLossScore",
            "fragmentationScore",
            "protectedAreaScore",
            "ecoregionScore",
        })

    def test_impact_direct_validation_guards(self) -> None:
        mock_ee = MockEEModule()
        valid_aoi = {
            "type": "Polygon",
            "coordinates": [[[77.1, 20.1], [77.2, 20.1], [77.2, 20.2], [77.1, 20.2], [77.1, 20.1]]],
        }
        with patch.object(impact, "ee", mock_ee):
            # Out-of-India route_coords rejected even when aoi_geometry is valid
            with self.assertRaises(ValueError):
                impact.assess_ecological_impact(
                    aoi_geometry=valid_aoi,
                    route_coords=[[10.0, 20.0], [77.2, 20.2]],
                )
            with self.assertRaises(ValueError):
                impact.assess_ecological_impact(aoi_geometry=valid_aoi, corridor_width_m=55000.0)
            with self.assertRaises(ValueError):
                impact.assess_ecological_impact(aoi_geometry=valid_aoi, scale=0)
            with self.assertRaises(ValueError):
                impact.assess_ecological_impact(aoi_geometry=valid_aoi, tree_cover_threshold=101)


class TestAccuracyAssessment(unittest.TestCase):
    """Tests for scripts/accuracy_assessment.py (Task M2)."""

    def test_confusion_matrix_kappa_and_target(self) -> None:
        # 9/10 correct -> 0.90 >= 0.80
        y_true = [1, 1, 1, 1, 1, 0, 0, 0, 0, 0]
        y_pred = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0]
        res = accuracy_assessment.compute_confusion_matrix(y_true, y_pred, labels=[0, 1])
        self.assertAlmostEqual(res["overallAccuracy"], 0.9)
        self.assertAlmostEqual(res["kappa"], 0.8)
        self.assertTrue(res["meetsTarget"])
        self.assertEqual(res["confusionMatrix"], [[5, 0], [1, 4]])

        # Below 0.80 target
        res_low = accuracy_assessment.compute_confusion_matrix([1, 1, 0, 0], [1, 0, 1, 0], labels=[0, 1])
        self.assertAlmostEqual(res_low["overallAccuracy"], 0.5)
        self.assertFalse(res_low["meetsTarget"])

    def test_empty_samples_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            accuracy_assessment.compute_confusion_matrix([], [])
        with self.assertRaises(ValueError):
            accuracy_assessment.evaluate_accuracy_metrics([])
        with self.assertRaises(ValueError):
            accuracy_assessment.evaluate_accuracy_metrics(None)
        with self.assertRaises(ValueError):
            accuracy_assessment.evaluate_accuracy_metrics({"type": "FeatureCollection", "features": []})

    def test_evaluate_accuracy_metrics_with_mocked_gee(self) -> None:
        mock_ee = MockEEModule()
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
            res = accuracy_assessment.evaluate_accuracy_metrics(fc, year=2024)
        self.assertEqual(res["predictionSource"], "gee_hansen_sampleRegions")
        self.assertEqual(res["sampleCount"], 4)
        self.assertTrue(res["meetsTarget"])

    def test_accuracy_validation_guards_and_gain_start_year(self) -> None:
        self.assertEqual(accuracy_assessment.GAIN_APPLICATION_START_YEAR, 2012)
        # Reject reserved label_property == "predicted_label", scale <= 0, OOB/non-finite coords
        with self.assertRaises(ValueError):
            accuracy_assessment.evaluate_accuracy_metrics(
                [{"predicted_label": 1}], predicted_labels=[1], label_property="predicted_label"
            )
        with self.assertRaises(ValueError):
            accuracy_assessment.evaluate_accuracy_metrics([1, 0], predicted_labels=[1, 0], scale=0)
        with self.assertRaises(ValueError):
            accuracy_assessment.extract_predictions_from_gee(
                [{"lon": 10.0, "lat": 20.0, "label": 1}], year=2024
            )
        with self.assertRaises(ValueError):
            accuracy_assessment.extract_predictions_from_gee(
                [{"lon": float("nan"), "lat": 20.0, "label": 1}], year=2024
            )

        # Verify gain band is only applied for year >= 2012
        mock_ee = MockEEModule()
        pts = [{"lon": 77.1, "lat": 20.1, "label": 1}]
        with patch.dict(sys.modules, {"ee": mock_ee}):
            mock_ee.tracker.reset()
            accuracy_assessment.extract_predictions_from_gee(pts, year=2008)
            ops_2008 = [op for op in mock_ee.tracker.operations if op[0] == "select"]
            self.assertFalse(any(op[1] == "gain" for op in ops_2008))

            mock_ee.tracker.reset()
            accuracy_assessment.extract_predictions_from_gee(pts, year=2015)
            ops_2015 = [op for op in mock_ee.tracker.operations if op[0] == "select"]
            self.assertTrue(any(op[1] == "gain" for op in ops_2015))


class TestTileServerCache(unittest.TestCase):
    """Tests for tile_server/cache.py (TTL expiry, LRU byte cap, single-flight)."""

    def test_ttl_expiry_and_lru_byte_eviction(self) -> None:
        now = [100.0]
        cache = TTLCache[str, bytes](max_entries=10, default_ttl_seconds=10.0, max_bytes=10, clock=lambda: now[0])

        cache.set("a", b"12345", size_bytes=5)
        cache.set("b", b"67890", size_bytes=5)
        self.assertEqual(cache.get("a"), b"12345")  # 'a' is now MRU, 'b' is LRU

        # Adding 5 bytes exceeds max_bytes=10 -> evicts LRU 'b'
        cache.set("c", b"xxxxx", size_bytes=5)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), b"12345")
        self.assertEqual(cache.get("c"), b"xxxxx")

        # Advance clock past TTL -> expires
        now[0] += 11.0
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.purge_expired(), 1)

    def test_single_flight_concurrent_get_or_set(self) -> None:
        tile_cache = TileServerCache()
        calls = 0
        lock = threading.Lock()
        barrier = threading.Barrier(8)

        def _factory() -> bytes:
            nonlocal calls
            time.sleep(0.02)
            with lock:
                calls += 1
            return b"\x89PNG\r\n\x1a\n"

        results = []

        def _worker() -> None:
            barrier.wait()
            results.append(tile_cache.get_or_set_tile("forest-cover", 5, 23, 14, _factory, year=2024))

        threads = [threading.Thread(target=_worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(calls, 1)
        self.assertEqual(len(results), 8)
        self.assertTrue(all(r == b"\x89PNG\r\n\x1a\n" for r in results))
        # _inflight_locks must be reference-counted and cleaned up after waiters finish
        self.assertEqual(len(tile_cache.tiles._cache._inflight_locks), 0)
        self.assertEqual(len(tile_cache.tiles._cache._inflight_waiters), 0)

        # Also verify cleanup when factory raises
        def _boom() -> bytes:
            raise RuntimeError("factory failed")

        with self.assertRaises(RuntimeError):
            tile_cache.get_or_set_tile("forest-cover", 5, 24, 14, _boom, year=2024)
        self.assertEqual(len(tile_cache.tiles._cache._inflight_locks), 0)
        self.assertEqual(len(tile_cache.tiles._cache._inflight_waiters), 0)


class TestCliDryRuns(unittest.TestCase):
    """Tests for scripts/db_migrate.py --dry-run and scripts/export_tiles.py --dry-run."""

    def test_db_migrate_dry_run_on_temp_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "mig_test.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript("""
                CREATE TABLE states (id INTEGER PRIMARY KEY, name TEXT UNIQUE, code TEXT, geometry TEXT NOT NULL, area_ha REAL, created_at TIMESTAMP, updated_at TIMESTAMP);
                CREATE TABLE districts (id INTEGER PRIMARY KEY, state_name TEXT NOT NULL, name TEXT NOT NULL, code TEXT, geometry TEXT NOT NULL, area_ha REAL, created_at TIMESTAMP, updated_at TIMESTAMP, UNIQUE(state_name, name));
                CREATE TABLE forest_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    region_type TEXT NOT NULL, region_name TEXT NOT NULL, state_name TEXT,
                    year_start INTEGER NOT NULL, year_end INTEGER NOT NULL, scale_used INTEGER NOT NULL,
                    method TEXT NOT NULL DEFAULT 'dynamic_world', tree_cover_threshold INTEGER NOT NULL DEFAULT 30,
                    forest_area_ha REAL, forest_cover_pct REAL, annual_loss_ha REAL, net_change_ha REAL,
                    trend_data TEXT, computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO states (name, code, geometry, area_ha) VALUES ('Bihar', 'BR', '{"type":"Polygon","coordinates":[[[84,25],[85,25],[85,26],[84,26],[84,25]]]}', 100.0);
            """)
            conn.commit()
            conn.close()

            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "db_migrate.py"), "--dry-run", "--sqlite-path", str(db_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Dry-run complete", proc.stdout)

    def test_export_tiles_dry_run(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "export_tiles.py"), "--dry-run", "--layers", "all", "--year", "2024"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Dry-run complete", proc.stdout)
        self.assertIn("COG=True", proc.stdout)


if __name__ == "__main__":
    unittest.main()
