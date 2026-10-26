-- ============================================================================
-- Smart Retail Intelligence — dataset registry (SQLite), migration 001
-- ============================================================================
-- Applied automatically by src/ingestion/registry.py on first use. The registry
-- is the system of record for dataset metadata; analytical data lives in the
-- per-dataset DuckDB warehouses referenced by dataset_versions.warehouse_file.
-- Paths stored here are relative to the dataset directory and are never sent
-- to the browser.
-- ============================================================================

CREATE TABLE IF NOT EXISTS datasets (
    dataset_id        TEXT PRIMARY KEY CHECK (dataset_id GLOB 'ds_[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    display_name      TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    source_kind       TEXT NOT NULL CHECK (source_kind IN ('upload', 'sample')),
    status            TEXT NOT NULL CHECK (status IN ('uploaded', 'processing', 'ready', 'failed', 'deleting')),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    source_file       TEXT NOT NULL,          -- relative to the dataset directory
    source_size_bytes INTEGER NOT NULL CHECK (source_size_bytes > 0),
    source_sha256     TEXT NOT NULL,
    inspection_json   TEXT,                   -- latest inspection (encoding, dialect, mapping proposal)
    current_version   INTEGER,                -- published version, NULL until the first successful load
    last_error        TEXT
);

CREATE TABLE IF NOT EXISTS dataset_versions (
    dataset_id     TEXT NOT NULL REFERENCES datasets (dataset_id) ON DELETE CASCADE,
    version        INTEGER NOT NULL CHECK (version > 0),
    status         TEXT NOT NULL CHECK (status IN ('building', 'ready', 'superseded', 'failed', 'cancelled')),
    created_at     TEXT NOT NULL,
    finished_at    TEXT,
    config_json    TEXT NOT NULL,             -- mapping + options: everything needed to reproduce the load
    config_sha256  TEXT NOT NULL,
    warehouse_file TEXT,                      -- relative to the dataset directory
    manifest_json  TEXT,                      -- counts, profiles, transformations, verification
    rows_read      INTEGER,
    rows_rejected  INTEGER,
    rows_excluded  INTEGER,
    rows_loaded    INTEGER,
    date_min       TEXT,
    date_max       TEXT,
    error          TEXT,
    PRIMARY KEY (dataset_id, version)
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id        TEXT PRIMARY KEY,
    dataset_id    TEXT NOT NULL REFERENCES datasets (dataset_id) ON DELETE CASCADE,
    version       INTEGER,
    kind          TEXT NOT NULL CHECK (kind IN ('ingest')),
    status        TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    stage         TEXT,
    progress_json TEXT,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    finished_at   TEXT,
    error         TEXT
);

CREATE INDEX IF NOT EXISTS idx_versions_dataset ON dataset_versions (dataset_id, status);
CREATE INDEX IF NOT EXISTS idx_jobs_dataset ON jobs (dataset_id, status);
