#!/usr/bin/env python3
"""
ForestWatch — Pre-compute Forest Metrics for Demo States Only

Pre-computes metrics for a few major states to demonstrate caching.
Run: python scripts/precompute_demo.py
"""

import os
import sys
import ee
import time
import json
from typing import List, Dict, Any

# Add scripts to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
from metrics import compute_metrics_for_geometry
from database import (
    init_db, upsert_state, upsert_district,
    get_all_states, get_districts_for_state,
    upsert_metrics, get_metrics_stats
)

# Configuration
EE_PROJECT = os.environ.get('EE_PROJECT', 'satellitedata-515017')
YEAR_START = 2015
YEAR_END = 2024

# Demo states - major forested states for good demo coverage
DEMO_STATES = [
    'Madhya Pradesh',      # Largest forest cover
    'Arunachal Pradesh',   # High forest cover
    'Chhattisgarh',        # Major forests
    'Maharashtra',         # Western Ghats
    'Karnataka',           # Western Ghats
    'Kerala',              # Western Ghats
    'Uttarakhand',         # Himalayan forests
    'Himachal Pradesh',    # Himalayan forests
    'Assam',               # Northeastern forests
    'Odisha',              # Eastern forests
    'Jharkhand',           # Central forests
    'Gujarat',             # Gir forest
    'Rajasthan',           # Desert + Aravallis
    'Tamil Nadu',          # Southern forests
    'Andhra Pradesh',      # Eastern Ghats
    'Telangana',           # Deccan forests
]

# Initialize Earth Engine
def init_ee():
    try:
        ee.Initialize(project=EE_PROJECT)
        print(f"✓ Earth Engine initialized: {EE_PROJECT}")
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


def compute_and_store_state(state: Dict[str, Any]) -> bool:
    """Compute metrics for a state and store in DB."""
    name = state['name']
    print(f"  Computing metrics for state: {name}...")

    try:
        metrics = compute_metrics_for_geometry(
            geometry=state['geometry'],
            year_start=YEAR_START,
            year_end=YEAR_END
        )
        upsert_metrics(
            region_type='state',
            region_name=name,
            year_start=YEAR_START,
            year_end=YEAR_END,
            scale_used=metrics.get('scaleUsed', 10),
            metrics=metrics
        )
        print(f"    ✓ {name}: {metrics['forestAreaHa']:.0f} ha forest, "
              f"{metrics['forestCoverPct']:.1f}% cover, "
              f"{metrics['annualLossHa']:.0f} ha/yr loss (scale: {metrics.get('scaleUsed')}m)")
        return True
    except Exception as e:
        print(f"    ✗ {name} failed: {e}")
        return False


def compute_and_store_district(state_name: str, district: Dict[str, Any]) -> bool:
    """Compute metrics for a district and store in DB."""
    name = district['name']
    print(f"    Computing metrics for district: {name}...")

    try:
        metrics = compute_metrics_for_geometry(
            geometry=district['geometry'],
            year_start=YEAR_START,
            year_end=YEAR_END
        )
        upsert_metrics(
            region_type='district',
            region_name=name,
            state_name=state_name,
            year_start=YEAR_START,
            year_end=YEAR_END,
            scale_used=metrics.get('scaleUsed', 10),
            metrics=metrics
        )
        print(f"      ✓ {name}: {metrics['forestAreaHa']:.0f} ha forest, "
              f"{metrics['forestCoverPct']:.1f}% cover")
        return True
    except Exception as e:
        print(f"      ✗ {name} failed: {e}")
        return False


def main():
    print("=" * 60)
    print("ForestWatch Demo Pre-computation")
    print(f"Year range: {YEAR_START}-{YEAR_END}")
    print(f"Demo states: {len(DEMO_STATES)}")
    print("=" * 60)

    init_ee()
    init_db()

    # Fetch and store all states
    print("\n1. Loading states from GAUL...")
    all_states = get_gaul_states()

    print("\n2. Storing state boundaries...")
    for state in all_states:
        upsert_state(state['name'], state['code'], state['geometry'])

    # Filter to demo states
    demo_state_objs = [s for s in all_states if s['name'] in DEMO_STATES]
    print(f"\n3. Computing metrics for {len(demo_state_objs)} demo states...")

    state_success = 0
    for i, state in enumerate(demo_state_objs, 1):
        print(f"  [{i}/{len(demo_state_objs)}]", end=" ")
        if compute_and_store_state(state):
            state_success += 1
        time.sleep(1)  # Rate limiting

    # Compute metrics for districts in demo states
    print("\n4. Computing district metrics for demo states...")
    district_success = 0
    district_total = 0

    for state in demo_state_objs:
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

        # Just compute first 5 districts per state for demo
        for district in districts[:5]:
            if compute_and_store_district(state['name'], district):
                district_success += 1
            time.sleep(0.5)

    # Print summary
    print("\n" + "=" * 60)
    print("DEMO PRE-COMPUTATION COMPLETE")
    print("=" * 60)
    print(f"States:     {state_success}/{len(demo_state_objs)} succeeded")
    print(f"Districts:  {district_success}/{district_total} succeeded (first 5 per state)")

    stats = get_metrics_stats()
    print(f"\nDatabase metrics cached:")
    print(f"  Total:    {stats.get('total', 0)}")
    print(f"  States:   {stats.get('state', 0)}")
    print(f"  Districts:{stats.get('district', 0)}")


if __name__ == '__main__':
    main()