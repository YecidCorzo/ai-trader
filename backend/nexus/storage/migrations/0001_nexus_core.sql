-- NEXUS Knowledge Core, schema v1.
-- Independent research database (never the AI Trader database).
-- Every research table is append-only: UPDATE and DELETE are refused by
-- triggers, so historical results can never be changed silently. A change is
-- a new version; a decision is a new status event; everything is audited.

CREATE TABLE experiments (
    experiment_id TEXT PRIMARY KEY CHECK (experiment_id GLOB 'NX-[0-9][0-9][0-9][0-9]'),
    title         TEXT NOT NULL CHECK (length(trim(title)) > 0),
    created_at    TEXT NOT NULL,
    created_by    TEXT NOT NULL CHECK (length(trim(created_by)) > 0)
);

CREATE TABLE experiment_versions (
    experiment_id       TEXT NOT NULL REFERENCES experiments (experiment_id),
    version             INTEGER NOT NULL CHECK (version >= 1),
    created_at          TEXT NOT NULL,
    created_by          TEXT NOT NULL,
    change_reason       TEXT NOT NULL CHECK (length(trim(change_reason)) > 0),
    status_at_creation  TEXT NOT NULL,
    research_question   TEXT NOT NULL,
    hypothesis          TEXT NOT NULL,
    rationale           TEXT NOT NULL,
    variables_json      TEXT NOT NULL,
    equations_json      TEXT NOT NULL,
    parameters_json     TEXT NOT NULL,
    config_json         TEXT NOT NULL,
    config_sha256       TEXT NOT NULL,
    data_sources_json   TEXT NOT NULL,
    dataset_versions_json TEXT NOT NULL,
    period_start        TEXT,
    period_end          TEXT,
    holdout_start       TEXT,
    holdout_end         TEXT,
    expected_outcome    TEXT NOT NULL,
    seeds_json          TEXT NOT NULL,
    results_json        TEXT NOT NULL,
    metrics_json        TEXT NOT NULL,
    limitations_json    TEXT NOT NULL,
    refutation_attempts_json TEXT NOT NULL,
    decision            TEXT NOT NULL,
    code_commit         TEXT NOT NULL,
    environment_json    TEXT NOT NULL,
    content_sha256      TEXT NOT NULL,
    PRIMARY KEY (experiment_id, version)
);

CREATE TABLE experiment_status_events (
    event_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id      TEXT NOT NULL REFERENCES experiments (experiment_id),
    from_status        TEXT,
    to_status          TEXT NOT NULL CHECK (to_status IN (
        'PROPOSED', 'APPROVED_FOR_EXPERIMENT', 'RUNNING', 'REJECTED', 'NEEDS_MORE_DATA',
        'VALIDATION_PENDING', 'VALIDATED_RESEARCH', 'PAPER_CANDIDATE', 'DEGRADED')),
    actor              TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    actor_type         TEXT NOT NULL CHECK (actor_type IN ('human', 'system', 'agent')),
    reason             TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    approval_reference TEXT,
    created_at         TEXT NOT NULL
);

CREATE INDEX idx_status_events_experiment ON experiment_status_events (experiment_id, event_id);

CREATE TABLE datasets (
    dataset_id      TEXT NOT NULL CHECK (dataset_id GLOB 'DS-[0-9][0-9][0-9][0-9]'),
    version         INTEGER NOT NULL CHECK (version >= 1),
    source          TEXT NOT NULL,
    venue           TEXT NOT NULL,
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('spot', 'perpetual', 'stock', 'index', 'news', 'other')),
    symbol          TEXT NOT NULL,
    interval        TEXT NOT NULL,
    period_start    TEXT,
    period_end      TEXT,
    row_count       INTEGER NOT NULL CHECK (row_count >= 0),
    content_sha256  TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    quality_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (dataset_id, version)
);

-- Tamper-evident log: entry_hash = sha256(prev_hash || canonical payload).
CREATE TABLE audit_log (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    actor        TEXT NOT NULL,
    action       TEXT NOT NULL,
    entity_type  TEXT NOT NULL,
    entity_id    TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash    TEXT NOT NULL,
    entry_hash   TEXT NOT NULL UNIQUE
);

-- Consecutive versions only (1, 2, 3...), no gaps, no rewrites.
CREATE TRIGGER experiment_versions_consecutive
BEFORE INSERT ON experiment_versions
WHEN NEW.version <> (SELECT COALESCE(MAX(version), 0) + 1 FROM experiment_versions
                     WHERE experiment_id = NEW.experiment_id)
BEGIN SELECT RAISE(ABORT, 'NEXUS: las versiones deben ser consecutivas'); END;

CREATE TRIGGER datasets_consecutive
BEFORE INSERT ON datasets
WHEN NEW.version <> (SELECT COALESCE(MAX(version), 0) + 1 FROM datasets
                     WHERE dataset_id = NEW.dataset_id)
BEGIN SELECT RAISE(ABORT, 'NEXUS: las versiones de dataset deben ser consecutivas'); END;

CREATE TRIGGER experiments_no_update BEFORE UPDATE ON experiments
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER experiments_no_delete BEFORE DELETE ON experiments
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER experiment_versions_no_update BEFORE UPDATE ON experiment_versions
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER experiment_versions_no_delete BEFORE DELETE ON experiment_versions
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER status_events_no_update BEFORE UPDATE ON experiment_status_events
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER status_events_no_delete BEFORE DELETE ON experiment_status_events
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER datasets_no_update BEFORE UPDATE ON datasets
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER datasets_no_delete BEFORE DELETE ON datasets
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'NEXUS: registro histórico inmutable'); END;
