-- NEXUS schema v2: an empty series is never a valid dataset.
-- Defence in depth for the check in KnowledgeCore.register_dataset.

CREATE TRIGGER datasets_not_empty
BEFORE INSERT ON datasets
WHEN NEW.row_count < 1
BEGIN SELECT RAISE(ABORT, 'NEXUS: un dataset sin filas no puede registrarse'); END;
