-- 006: Functional researcher roles so users can define any team composition.

ALTER TABLE vpi_researchers ADD COLUMN role TEXT NOT NULL DEFAULT 'proposer';

UPDATE vpi_researchers SET role = 'formal_theorist' WHERE agent_id = 'theorist' AND is_default = 1;
UPDATE vpi_researchers SET role = 'computational' WHERE agent_id = 'computational' AND is_default = 1;
UPDATE vpi_researchers SET role = 'phenomenologist' WHERE agent_id = 'phenomenologist' AND is_default = 1;
UPDATE vpi_researchers SET role = 'referee' WHERE agent_id = 'referee' AND is_default = 1;
UPDATE vpi_researchers SET role = 'scholar' WHERE agent_id = 'scholar_1' AND is_default = 1;
UPDATE vpi_researchers SET role = 'repair_scholar' WHERE agent_id = 'scholar_2' AND is_default = 1;
