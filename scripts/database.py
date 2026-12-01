"""
ForestWatch — Database Module
SQLite storage for pre-computed forest metrics.
"""

import os
import json
import sqlite3
from datetime import datetime
from typing import Optional, Dict, Any, List
from contextlib import contextmanager

# Database path
DB_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
DB_PATH = os.path.join(DB_DIR, "forestwatch.db")

# Ensure data directory exists
os.makedirs(DB_DIR, exist_ok=True)


def get_connection():
    """Get a database connection with row factory."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialize database schema."""
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS states (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                code TEXT,
                geometry TEXT NOT NULL,  -- GeoJSON
                area_ha REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS districts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                state_name TEXT NOT NULL,
                name TEXT NOT NULL,
                code TEXT,
                geometry TEXT NOT NULL,  -- GeoJSON
                area_ha REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(state_name, name)
            );

            CREATE TABLE IF NOT EXISTS forest_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                region_type TEXT NOT NULL,  -- 'state' or 'district'
                region_name TEXT NOT NULL,
                state_name TEXT,  -- for districts
                year_start INTEGER NOT NULL,
                year_end INTEGER NOT NULL,
                scale_used INTEGER NOT NULL,
                forest_area_ha REAL,
                forest_cover_pct REAL,
                annual_loss_ha REAL,
                net_change_ha REAL,
                trend_data TEXT,  -- JSON array
                computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(region_type, region_name, state_name, year_start, year_end)
            );

            CREATE INDEX IF NOT EXISTS idx_metrics_state
                ON forest_metrics(region_type, region_name, state_name);
            CREATE INDEX IF NOT EXISTS idx_metrics_year_range
                ON forest_metrics(year_start, year_end);
        """)
        conn.commit()


@contextmanager
def db_cursor():
    """Context manager for database operations."""
    conn = get_connection()
    try:
        yield conn.cursor()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ============================================
# State/District CRUD
# ============================================

def upsert_state(name: str, code: str, geometry: Dict[str, Any], area_ha: float = None):
    """Insert or update a state."""
    with db_cursor() as cur:
        cur.execute("""
            INSERT INTO states (name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
        """, (name, code, json.dumps(geometry), area_ha))


def upsert_district(state_name: str, name: str, code: str, geometry: Dict[str, Any], area_ha: float = None):
    """Insert or update a district."""
    with db_cursor() as cur:
        cur.execute("""
            INSERT INTO districts (state_name, name, code, geometry, area_ha, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_name, name) DO UPDATE SET
                code = excluded.code,
                geometry = excluded.geometry,
                area_ha = excluded.area_ha,
                updated_at = CURRENT_TIMESTAMP
        """, (state_name, name, code, json.dumps(geometry), area_ha))


def get_all_states() -> List[Dict[str, Any]]:
    """Get all states with geometry."""
    with db_cursor() as cur:
        cur.execute("SELECT name, code, geometry, area_ha FROM states ORDER BY name")
        return [dict(row) for row in cur.fetchall()]


def get_districts_for_state(state_name: str) -> List[Dict[str, Any]]:
    """Get all districts for a state."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT name, code, geometry, area_ha
            FROM districts
            WHERE state_name = ?
            ORDER BY name
        """, (state_name,))
        return [dict(row) for row in cur.fetchall()]


def get_state_geometry(state_name: str) -> Optional[Dict[str, Any]]:
    """Get geometry for a state."""
    with db_cursor() as cur:
        cur.execute("SELECT geometry FROM states WHERE name = ?", (state_name,))
        row = cur.fetchone()
        return json.loads(row['geometry']) if row else None


def get_district_geometry(state_name: str, district_name: str) -> Optional[Dict[str, Any]]:
    """Get geometry for a district."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT geometry FROM districts
            WHERE state_name = ? AND name = ?
        """, (state_name, district_name))
        row = cur.fetchone()
        return json.loads(row['geometry']) if row else None


# ============================================
# Forest Metrics CRUD
# ============================================

def upsert_metrics(
    region_type: str,
    region_name: str,
    year_start: int,
    year_end: int,
    scale_used: int,
    metrics: Dict[str, Any],
    state_name: str = None
):
    """Insert or update forest metrics."""
    trend_json = json.dumps(metrics.get('trendData', []))
    with db_cursor() as cur:
        cur.execute("""
            INSERT INTO forest_metrics (
                region_type, region_name, state_name,
                year_start, year_end, scale_used,
                forest_area_ha, forest_cover_pct,
                annual_loss_ha, net_change_ha,
                trend_data, computed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(region_type, region_name, state_name, year_start, year_end) DO UPDATE SET
                scale_used = excluded.scale_used,
                forest_area_ha = excluded.forest_area_ha,
                forest_cover_pct = excluded.forest_cover_pct,
                annual_loss_ha = excluded.annual_loss_ha,
                net_change_ha = excluded.net_change_ha,
                trend_data = excluded.trend_data,
                computed_at = CURRENT_TIMESTAMP
        """, (
            region_type, region_name, state_name,
            year_start, year_end, scale_used,
            metrics.get('forestAreaHa'),
            metrics.get('forestCoverPct'),
            metrics.get('annualLossHa'),
            metrics.get('netChangeHa'),
            trend_json
        ))


def get_metrics(
    region_type: str,
    region_name: str,
    year_start: int = 2015,
    year_end: int = 2024,
    state_name: str = None
) -> Optional[Dict[str, Any]]:
    """Get pre-computed metrics from database."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT * FROM forest_metrics
            WHERE region_type = ? AND region_name = ?
              AND year_start = ? AND year_end = ?
              AND (state_name = ? OR state_name IS NULL)
            ORDER BY computed_at DESC
            LIMIT 1
        """, (region_type, region_name, year_start, year_end, state_name))
        row = cur.fetchone()
        if not row:
            return None

        return {
            'forestAreaHa': row['forest_area_ha'],
            'forestCoverPct': row['forest_cover_pct'],
            'annualLossHa': row['annual_loss_ha'],
            'netChangeHa': row['net_change_ha'],
            'trendData': json.loads(row['trend_data']) if row['trend_data'] else [],
            'scaleUsed': row['scale_used'],
            'fromCache': True,
            'computedAt': row['computed_at']
        }


def get_metrics_stats() -> Dict[str, int]:
    """Get cache statistics."""
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) as total FROM forest_metrics")
        total = cur.fetchone()['total']
        cur.execute("""
            SELECT region_type, COUNT(*) as count
            FROM forest_metrics
            GROUP BY region_type
        """)
        by_type = {row['region_type']: row['count'] for row in cur.fetchall()}
        return {'total': total, **by_type}


# Initialize on import
init_db()