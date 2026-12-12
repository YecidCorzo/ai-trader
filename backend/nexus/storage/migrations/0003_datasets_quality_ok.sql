-- NEXUS schema v3: only data that passed the quality checks can be a research
-- dataset. Defence in depth for KnowledgeCore.register_dataset. Defective data
-- kept for diagnosis must live in a separate store, never in this table.

CREATE TRIGGER datasets_quality_ok
BEFORE INSERT ON datasets
WHEN json_valid(NEW.quality_json) = 0 OR json_type(NEW.quality_json, '$.ok') IS NOT 'true'
BEGIN SELECT RAISE(ABORT, 'NEXUS: solo se registran datasets con calidad ok=true'); END;
