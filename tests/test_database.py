"""Unit tests for scripts/database.py (offline, temp SQLite DB)."""

from __future__ import annotations

import importlib
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
for _p in (str(ROOT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import database  # noqa: E402


class TestDatabase(unittest.TestCase):
    """Tests for SQLite WAL mode, NULL isolation, unique index dedup, and caching."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_file = Path(self._tmpdir.name) / "test_forestwatch.db"
        self._orig_env = os.environ.get("FORESTWATCH_DB_PATH")
        self._orig_db_path = database.DB_PATH

        os.environ["FORESTWATCH_DB_PATH"] = str(self._db_file)
        importlib.reload(database)
        database.invalidate_region_cache()

    def tearDown(self) -> None:
        database.invalidate_region_cache()
        if self._orig_env is None:
            os.environ.pop("FORESTWATCH_DB_PATH", None)
        else:
            os.environ["FORESTWATCH_DB_PATH"] = self._orig_env
        database.DB_PATH = self._orig_db_path
        importlib.reload(database)
        database.invalidate_region_cache()
        self._tmpdir.cleanup()

    def test_wal_mode_enabled(self) -> None:
        conn = database.get_connection()
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
        finally:
            conn.close()

    def test_state_name_null_isolation(self) -> None:
        state_metrics = {
            "forestAreaHa": 1234.5,
            "forestCoverPct": 12.3,
            "annualLossHa": 45.6,
            "netChangeHa": -100.0,
            "trendData": [{"year": 2024, "forestAreaHa": 1234.5}],
        }
        district_metrics = {
            "forestAreaHa": 200.0,
            "forestCoverPct": 8.0,
            "annualLossHa": 2.0,
            "netChangeHa": -10.0,
            "trendData": [{"year": 2024, "forestAreaHa": 200.0}],
        }

        database.upsert_metrics(
            region_type="state",
            region_name="Karnataka",
            year_start=2015,
            year_end=2024,
            scale_used=30,
            metrics=state_metrics,
            state_name=None,
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        database.upsert_metrics(
            region_type="district",
            region_name="Karnataka",
            year_start=2015,
            year_end=2024,
            scale_used=30,
            metrics=district_metrics,
            state_name="Karnataka",
            method="hansen_gfc",
            tree_cover_threshold=30,
        )

        # Querying with state_name=None must ONLY return the NULL state_name row
        res_null = database.get_metrics(
            region_type="state",
            region_name="Karnataka",
            year_start=2015,
            year_end=2024,
            state_name=None,
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        self.assertIsNotNone(res_null)
        self.assertAlmostEqual(res_null["forestAreaHa"], 1234.5)

        # Querying state row with a non-NULL state_name must NOT match the NULL row
        res_mismatch = database.get_metrics(
            region_type="state",
            region_name="Karnataka",
            year_start=2015,
            year_end=2024,
            state_name="Karnataka",
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        self.assertIsNone(res_mismatch)

        # Querying district row with state_name=None must NOT match the district row
        res_dist_null = database.get_metrics(
            region_type="district",
            region_name="Karnataka",
            year_start=2015,
            year_end=2024,
            state_name=None,
            method="hansen_gfc",
            tree_cover_threshold=30,
        )
        self.assertIsNone(res_dist_null)

    def test_unique_norm_index_deduplication_across_method_threshold_and_null_state(self) -> None:
        base = {
            "forestAreaHa": 500.0,
            "forestCoverPct": 20.0,
            "annualLossHa": 5.0,
            "netChangeHa": -20.0,
            "trendData": [],
        }
        updated = {**base, "forestAreaHa": 650.0}

        # Two upserts with state_name=None, same method & threshold -> 1 row (updated)
        database.upsert_metrics(
            "state", "Assam", 2015, 2024, 30, base, state_name=None, method="hansen_gfc", tree_cover_threshold=30
        )
        database.upsert_metrics(
            "state", "Assam", 2015, 2024, 30, updated, state_name=None, method="hansen_gfc", tree_cover_threshold=30
        )

        # Different method -> separate row
        database.upsert_metrics(
            "state", "Assam", 2015, 2024, 10, base, state_name=None, method="dynamic_world", tree_cover_threshold=30
        )
        # Different threshold -> separate row
        database.upsert_metrics(
            "state", "Assam", 2015, 2024, 30, base, state_name=None, method="hansen_gfc", tree_cover_threshold=10
        )

        stats = database.get_metrics_stats()
        self.assertEqual(stats["total"], 3)

        got = database.get_metrics(
            "state", "Assam", 2015, 2024, state_name=None, method="hansen_gfc", tree_cover_threshold=30
        )
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["forestAreaHa"], 650.0)

        # Verify idx_metrics_unique_norm exists in sqlite_master
        with database.db_cursor() as cur:
            row = cur.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_metrics_unique_norm'"
            ).fetchone()
            self.assertIsNotNone(row)

    def test_legacy_table_migration_deduplicates_null_state_rows(self) -> None:
        legacy_db = Path(self._tmpdir.name) / "legacy.db"
        conn = sqlite3.connect(str(legacy_db))
        conn.executescript("""
            CREATE TABLE states (id INTEGER PRIMARY KEY, name TEXT UNIQUE, code TEXT, geometry TEXT NOT NULL, area_ha REAL, created_at TIMESTAMP, updated_at TIMESTAMP);
            CREATE TABLE districts (id INTEGER PRIMARY KEY, state_name TEXT NOT NULL, name TEXT NOT NULL, code TEXT, geometry TEXT NOT NULL, area_ha REAL, created_at TIMESTAMP, updated_at TIMESTAMP, UNIQUE(state_name, name));
            CREATE TABLE forest_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                region_type TEXT NOT NULL,
                region_name TEXT NOT NULL,
                state_name TEXT,
                year_start INTEGER NOT NULL,
                year_end INTEGER NOT NULL,
                scale_used INTEGER NOT NULL,
                forest_area_ha REAL,
                forest_cover_pct REAL,
                annual_loss_ha REAL,
                net_change_ha REAL,
                trend_data TEXT,
                computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(region_type, region_name, state_name, year_start, year_end)
            );
            INSERT INTO forest_metrics (region_type, region_name, state_name, year_start, year_end, scale_used, forest_area_ha)
            VALUES ('state', 'Goa', NULL, 2015, 2024, 10, 100.0);
            INSERT INTO forest_metrics (region_type, region_name, state_name, year_start, year_end, scale_used, forest_area_ha)
            VALUES ('state', 'Goa', NULL, 2015, 2024, 10, 150.0);
        """)
        conn.commit()
        conn.close()

        os.environ["FORESTWATCH_DB_PATH"] = str(legacy_db)
        importlib.reload(database)

        stats = database.get_metrics_stats()
        self.assertEqual(stats["total"], 1)
        got = database.get_metrics("state", "Goa", 2015, 2024, state_name=None, method="dynamic_world", tree_cover_threshold=30)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["forestAreaHa"], 150.0)

    def test_bulk_upserts_and_in_memory_cache_hit_and_invalidation(self) -> None:
        geom = {"type": "Polygon", "coordinates": [[[77.0, 20.0], [77.5, 20.0], [77.5, 20.5], [77.0, 20.5], [77.0, 20.0]]]}
        self.assertEqual(database.upsert_states_bulk([]), 0)
        self.assertEqual(database.upsert_districts_bulk([]), 0)

        inserted_states = database.upsert_states_bulk([
            {"name": "Bihar", "code": "BR", "geometry": geom, "area_ha": 1000.0},
            {"name": "Kerala", "code": "KL", "geometry": geom, "area_ha": 2000.0},
        ])
        self.assertEqual(inserted_states, 2)

        inserted_dists = database.upsert_districts_bulk([
            {"state_name": "Bihar", "name": "Patna", "code": "PT", "geometry": geom, "area_ha": 150.0},
            {"state_name": "Bihar", "name": "Gaya", "code": "GY", "geometry": geom, "area_ha": 250.0},
        ])
        self.assertEqual(inserted_dists, 2)

        # Prime caches
        states_first = database.get_all_states()
        self.assertEqual([s["name"] for s in states_first], ["Bihar", "Kerala"])
        dists_first = database.get_districts_for_state("Bihar")
        self.assertEqual([d["name"] for d in dists_first], ["Gaya", "Patna"])

        # Second read must hit in-memory cache without opening DB cursor
        with patch.object(database, "db_cursor", side_effect=AssertionError("Cache miss!")) as _:
            states_cached = database.get_all_states()
            dists_cached = database.get_districts_for_state("Bihar")
            self.assertEqual(len(states_cached), 2)
            self.assertEqual(len(dists_cached), 2)
            self.assertEqual(database.get_state_geometry("Bihar"), geom)
            self.assertEqual(database.get_district_geometry("Bihar", "Patna"), geom)

        # Upsert invalidates cache and subsequent read sees updated row
        database.upsert_state("Bihar", "BR2", geom, area_ha=1111.0)
        states_after = database.get_all_states()
        bihar = next(s for s in states_after if s["name"] == "Bihar")
        self.assertEqual(bihar["code"], "BR2")

        database.upsert_district("Bihar", "Patna", "PT2", geom, area_ha=180.0)
        dists_after = database.get_districts_for_state("Bihar")
        patna = next(d for d in dists_after if d["name"] == "Patna")
        self.assertEqual(patna["code"], "PT2")

        # Verify single-query get_district_metrics_map prefers hansen_gfc/30 and isolates state_name
        database.upsert_metrics(
            "district", "Patna", 2015, 2024, 10,
            {"forestAreaHa": 111.0, "forestCoverPct": 1.1, "trendData": []},
            state_name="Bihar", method="dynamic_world", tree_cover_threshold=30,
        )
        database.upsert_metrics(
            "district", "Patna", 2015, 2024, 30,
            {"forestAreaHa": 222.0, "forestCoverPct": 2.2, "trendData": []},
            state_name="Bihar", method="hansen_gfc", tree_cover_threshold=30,
        )
        metrics_map = database.get_district_metrics_map("Bihar")
        self.assertIn("Patna", metrics_map)
        self.assertAlmostEqual(metrics_map["Patna"]["forestAreaHa"], 222.0)
        self.assertEqual(database.get_district_metrics_map("Kerala"), {})


if __name__ == "__main__":
    unittest.main()
