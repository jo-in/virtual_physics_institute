-- 006: Functional researcher roles so users can define any team composition.

ALTER TABLE vpi_researchers ADD COLUMN role TEXT NOT NULL DEFAULT 'proposer';
