#!/usr/bin/env python3
"""
ForestWatch — Pre-compute Forest Metrics for All States and Districts

This script:
1. Fetches all Indian states and districts from GAUL 2025
2. Computes forest metrics for each (2015-2024, 10-year trend) using Hansen GFC
   by default (or Dynamic World legacy when `--dataset dw` is specified)
3. Stores results in SQLite database for instant API queries

Runs in: GEE (GAUL 2025 boundaries & forest metrics computation) +
         Local (SQLite cache persistence via `scripts/database.py`)

Run: EE_PROJECT=<your-project> python scripts/precompute_metrics.py [--dataset hansen|dw]
"""

import argparse
import os
import sys
import ee
import time
from typing import List, Dict, Any

# Add scripts to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
from metrics import compute_metrics_for_geometry
from metrics_hansen import compute_metrics_hansen
from database import (
    init_db, upsert_state, upsert_district,
    upsert_metrics, get_metrics_stats
)

# Configuration (EE_PROJECT must be provided via environment)
EE_PROJECT = os.environ.get('EE_PROJECT')
YEAR_START = 2015
YEAR_END = 2024


def init_ee():
    """Initialize Google Earth Engine using EE_PROJECT from environment."""
    project = EE_PROJECT or os.environ.get('EE_PROJECT')
    if not project:
        raise ValueError("EE_PROJECT environment variable is required to initialize Earth Engine")
    try:
        ee.Initialize(project=project)
        print(f"✓ Earth Engine initialized: {project}")
    except Exception as e:
        print(f"✗ EE Initialization failed: {e}")
        sys.exit(1)


def get_gaul_states() -> List[Dict[str, Any]]:
    """Fetch all Indian states from GAUL 2025 Level 1."""
    print("Fetching states from GAUL 2025...")
    gaul = ee.FeatureCollection('FAO/GAUL/2025/level1')
    india_states = gaul.filter(ee.Filter.eq('GAUL0_NAME', 'India'))
    geojson = india_states.getInfo()

    states = []
    for feature in geojson['features']:
        props = feature['properties']
        states.append({
            'name': props.get('GAUL1_NAME', 'Unknown'),
            'code': props.get('GAUL1_CODE', ''),
            'geometry': feature['geometry']
        })
    print(f"  Found {len(states)} states")
    return states


def get_gaul_districts(state_name: str) -> List[Dict[str, Any]]:
    """Fetch districts for a state from GAUL 2025 Level 2."""
    gaul = ee.FeatureCollection('FAO/GAUL/2025/level2')
    india_districts = gaul.filter(ee.Filter.eq('GAUL0_NAME', 'India'))
    state_districts = india_districts.filter(ee.Filter.eq('GAUL1_NAME', state_name))

    count = state_districts.size().getInfo()
    if count == 0:
        return []

    geojson = state_districts.getInfo()
    districts = []
    for feature in geojson['features']:
        props = feature['properties']
        districts.append({
            'name': props.get('GAUL2_NAME', 'Unknown'),
            'code': props.get('GAUL2_CODE', ''),
            'geometry': feature['geometry']
        })
    return districts


def _compute_metrics(geometry: Dict[str, Any], use_hansen: bool) -> Dict[str, Any]:
    """Dispatch metrics computation to Hansen GFC (default) or Dynamic World."""
    if use_hansen:
        return compute_metrics_hansen(
            geometry=geometry,
            year_start=YEAR_START,
            year_end=YEAR_END
        )
    return compute_metrics_for_geometry(
        geometry=geometry,
        year_start=YEAR_START,
        year_end=YEAR_END
    )


def compute_and_store_state(
    state: Dict[str, Any],
    use_hansen: bool = True
) -> bool:
    """Compute metrics for a state and store in DB."""
    name = state['name']
    print(f"  Computing metrics for state: {name}...")

    try:
        metrics = _compute_metrics(state['geometry'], use_hansen=use_hansen)
        default_scale = 30 if use_hansen else 10
        upsert_metrics(
            region_type='state',
            region_name=name,
            year_start=YEAR_START,
            year_end=YEAR_END,
            scale_used=metrics.get('scaleUsed', default_scale),
            metrics=metrics,
            method="hansen_gfc" if use_hansen else "dynamic_world",
            tree_cover_threshold=int(metrics.get("methodology", {}).get("treeCoverThreshold", 30)),
        )
        print(f"    ✓ {name}: {metrics['forestAreaHa']:.0f} ha forest, "
              f"{metrics['forestCoverPct']:.1f}% cover, "
              f"{metrics['annualLossHa']:.0f} ha/yr loss")
        return True
    except Exception as e:
        print(f"    ✗ {name} failed: {e}")
        return False


def compute_and_store_district(
    state_name: str,
    district: Dict[str, Any],
    use_hansen: bool = True
) -> bool:
    """Compute metrics for a district and store in DB."""
    name = district['name']
    print(f"    Computing metrics for district: {name}...")

    try:
        metrics = _compute_metrics(district['geometry'], use_hansen=use_hansen)
        default_scale = 30 if use_hansen else 10
        upsert_metrics(
            region_type='district',
            region_name=name,
            state_name=state_name,
            year_start=YEAR_START,
            year_end=YEAR_END,
            scale_used=metrics.get('scaleUsed', default_scale),
            metrics=metrics,
            method="hansen_gfc" if use_hansen else "dynamic_world",
            tree_cover_threshold=int(metrics.get("methodology", {}).get("treeCoverThreshold", 30)),
        )
        print(f"      ✓ {name}: {metrics['forestAreaHa']:.0f} ha forest, "
              f"{metrics['forestCoverPct']:.1f}% cover")
        return True
    except Exception as e:
        print(f"      ✗ {name} failed: {e}")
        return False


def main(use_hansen: bool = True):
    dataset_label = "Hansen GFC (30m)" if use_hansen else "Dynamic World (10m legacy)"
    print("=" * 60)
    print("ForestWatch Pre-computation")
    print(f"Dataset:    {dataset_label}")
    print(f"Year range: {YEAR_START}-{YEAR_END}")
    print("=" * 60)

    init_ee()
    init_db()

    # Fetch and store all states
    print("\n1. Loading states from GAUL...")
    states = get_gaul_states()

    print("\n2. Storing state boundaries...")
    for state in states:
        upsert_state(state['name'], state['code'], state['geometry'])

    # Compute metrics for states
    print(f"\n3. Computing state metrics ({YEAR_START}-{YEAR_END})...")
    state_success = 0
    state_total = len(states)

    for i, state in enumerate(states, 1):
        print(f"  [{i}/{state_total}]", end=" ")
        if compute_and_store_state(state, use_hansen=use_hansen):
            state_success += 1
        time.sleep(1)  # Small delay to avoid rate limits

    # Fetch and compute district metrics
    print("\n4. Loading districts and computing metrics...")
    district_success = 0
    district_total = 0

    for state in states:
        districts = get_gaul_districts(state['name'])
        if not districts:
            continue

        print(f"  State: {state['name']} ({len(districts)} districts)")
        for district in districts:
            upsert_district(
                state['name'], district['name'], district['code'],
                district['geometry']
            )
            district_total += 1

        for district in districts:
            if compute_and_store_district(state['name'], district, use_hansen=use_hansen):
                district_success += 1
            time.sleep(0.5)  # Rate limiting

    # Print summary
    print("\n" + "=" * 60)
    print("PRE-COMPUTATION COMPLETE")
    print("=" * 60)
    print(f"States:     {state_success}/{state_total} succeeded")
    print(f"Districts:  {district_success}/{district_total} succeeded")

    stats = get_metrics_stats()
    print("\nDatabase metrics cached:")
    print(f"  Total:    {stats.get('total', 0)}")
    print(f"  States:   {stats.get('state', 0)}")
    print(f"  Districts:{stats.get('district', 0)}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="ForestWatch Full Pre-computation")
    parser.add_argument(
        '--dataset', choices=['hansen', 'dw'], default='hansen',
        help="Dataset to use: 'hansen' (default) or 'dw' (Dynamic World legacy)"
    )
    args = parser.parse_args()
    main(use_hansen=(args.dataset == 'hansen'))
