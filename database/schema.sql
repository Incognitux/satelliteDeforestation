-- ForestWatch PostgreSQL + PostGIS Schema (Task D1)
-- Compatible with PostgreSQL 15+ and PostGIS 3+.

CREATE EXTENSION IF NOT EXISTS postgis;

-- ============================================
-- Administrative Boundaries (India only)
-- ============================================

CREATE TABLE IF NOT EXISTS states (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    code TEXT,
    geometry GEOMETRY(Geometry, 4326) NOT NULL,
    area_ha DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_states_geom
    ON states USING GIST (geometry);

CREATE TABLE IF NOT EXISTS districts (
    id SERIAL PRIMARY KEY,
    state_name TEXT NOT NULL REFERENCES states(name) ON UPDATE CASCADE ON DELETE CASCADE,
    name TEXT NOT NULL,
    code TEXT,
    geometry GEOMETRY(Geometry, 4326) NOT NULL,
    area_ha DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (state_name, name)
);

CREATE INDEX IF NOT EXISTS idx_districts_state_name
    ON districts USING BTREE (state_name, name);
CREATE INDEX IF NOT EXISTS idx_districts_geom
    ON districts USING GIST (geometry);

-- ============================================
-- Pre-computed Forest Metrics Cache
-- ============================================

CREATE TABLE IF NOT EXISTS forest_metrics (
    id SERIAL PRIMARY KEY,
    region_type TEXT NOT NULL CHECK (region_type IN ('state', 'district')),
    region_name TEXT NOT NULL,
    state_name TEXT,
    year_start INTEGER NOT NULL,
    year_end INTEGER NOT NULL,
    scale_used INTEGER NOT NULL,
    method TEXT NOT NULL DEFAULT 'dynamic_world',
    tree_cover_threshold INTEGER NOT NULL DEFAULT 30,
    forest_area_ha DOUBLE PRECISION,
    forest_cover_pct DOUBLE PRECISION,
    annual_loss_ha DOUBLE PRECISION,
    net_change_ha DOUBLE PRECISION,
    trend_data JSONB NOT NULL DEFAULT '[]'::jsonb,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_forest_metrics_unique_norm
    ON forest_metrics (
        region_type,
        region_name,
        COALESCE(state_name, ''),
        year_start,
        year_end,
        method,
        tree_cover_threshold
    );

CREATE INDEX IF NOT EXISTS idx_forest_metrics_lookup
    ON forest_metrics USING BTREE (region_type, region_name, state_name);
CREATE INDEX IF NOT EXISTS idx_forest_metrics_years
    ON forest_metrics USING BTREE (year_start, year_end);
CREATE INDEX IF NOT EXISTS idx_forest_metrics_method
    ON forest_metrics USING BTREE (method, tree_cover_threshold);

-- ============================================
-- Persistent Async Jobs & Computed Routes
-- ============================================

CREATE TABLE IF NOT EXISTS routing_jobs (
    id UUID PRIMARY KEY,
    job_type TEXT NOT NULL DEFAULT 'route' CHECK (job_type IN ('route', 'metrics')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    request_payload JSONB NOT NULL,
    result_payload JSONB,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_routing_jobs_status_created
    ON routing_jobs USING BTREE (status, created_at DESC);

CREATE TABLE IF NOT EXISTS routes (
    id SERIAL PRIMARY KEY,
    job_id UUID REFERENCES routing_jobs(id) ON DELETE SET NULL,
    infrastructure_type TEXT NOT NULL CHECK (infrastructure_type IN ('road', 'railway', 'rail', 'pipeline', 'transmission')),
    method TEXT NOT NULL,
    boundary_source TEXT NOT NULL DEFAULT 'buffer_fallback',
    start_point GEOMETRY(Point, 4326) NOT NULL,
    end_point GEOMETRY(Point, 4326) NOT NULL,
    eco_geometry GEOMETRY(Geometry, 4326),
    direct_geometry GEOMETRY(Geometry, 4326),
    eco_distance_km DOUBLE PRECISION,
    direct_distance_km DOUBLE PRECISION,
    eco_forest_crossed_ha DOUBLE PRECISION,
    direct_forest_crossed_ha DOUBLE PRECISION,
    forest_savings_ha DOUBLE PRECISION,
    percent_reduction DOUBLE PRECISION,
    ecological_risk_score DOUBLE PRECISION,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_routes_job_id
    ON routes USING BTREE (job_id);
CREATE INDEX IF NOT EXISTS idx_routes_infra_created
    ON routes USING BTREE (infrastructure_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_routes_start_geom
    ON routes USING GIST (start_point);
CREATE INDEX IF NOT EXISTS idx_routes_end_geom
    ON routes USING GIST (end_point);
CREATE INDEX IF NOT EXISTS idx_routes_eco_geom
    ON routes USING GIST (eco_geometry);
CREATE INDEX IF NOT EXISTS idx_routes_direct_geom
    ON routes USING GIST (direct_geometry);
