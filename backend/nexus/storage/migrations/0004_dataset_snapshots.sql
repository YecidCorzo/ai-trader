-- NEXUS schema v4 (Phase 2): every research dataset is backed by a stored,
-- content-addressed snapshot, and defective data lives in a separate table.

-- Snapshot backing each dataset version. Inserted in the same transaction as
-- the dataset row, *before* it; the trigger below makes a dataset row without
-- its snapshot impossible.
CREATE TABLE dataset_snapshots (
    dataset_id      TEXT NOT NULL CHECK (dataset_id GLOB 'DS-[0-9][0-9][0-9][0-9]'),
    version         INTEGER NOT NULL CHECK (version >= 1),
    content_sha256  TEXT NOT NULL CHECK (length(content_sha256) = 64),
    file_sha256     TEXT NOT NULL CHECK (length(file_sha256) = 64),
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    relative_path   TEXT NOT NULL,
    serialization   TEXT NOT NULL,
    compression     TEXT NOT NULL,
    row_count       INTEGER NOT NULL CHECK (row_count >= 1),
    created_at      TEXT NOT NULL,
    PRIMARY KEY (dataset_id, version)
);

CREATE TRIGGER datasets_require_snapshot
BEFORE INSERT ON datasets
WHEN NOT EXISTS (SELECT 1 FROM dataset_snapshots s
                 WHERE s.dataset_id = NEW.dataset_id AND s.version = NEW.version
                   AND s.content_sha256 = NEW.content_sha256 AND s.row_count = NEW.row_count)
BEGIN SELECT RAISE(ABORT, 'NEXUS: un dataset necesita su instantánea almacenada'); END;

CREATE TRIGGER dataset_snapshots_no_update BEFORE UPDATE ON dataset_snapshots
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER dataset_snapshots_no_delete BEFORE DELETE ON dataset_snapshots
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;

-- Defective data kept for diagnosis only. Experiments can never cite DG-*.
CREATE TABLE data_diagnostics (
    diagnostic_id   TEXT PRIMARY KEY CHECK (diagnostic_id GLOB 'DG-[0-9][0-9][0-9][0-9]'),
    source          TEXT NOT NULL,
    venue           TEXT NOT NULL,
    instrument_type TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    period_start    TEXT,
    period_end      TEXT,
    row_count       INTEGER NOT NULL CHECK (row_count >= 0),
    content_sha256  TEXT NOT NULL CHECK (length(content_sha256) = 64),
    file_sha256     TEXT NOT NULL CHECK (length(file_sha256) = 64),
    manifest_sha256 TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
    relative_path   TEXT NOT NULL,
    reason          TEXT NOT NULL,
    quality_json    TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TRIGGER data_diagnostics_no_update BEFORE UPDATE ON data_diagnostics
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER data_diagnostics_no_delete BEFORE DELETE ON data_diagnostics
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
