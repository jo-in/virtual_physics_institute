-- 015: Add requires_live_llm flag to projects (Tier 2 physics seeds live in PhysicsDomainPlugin.seed_defaults()).

ALTER TABLE vpi_projects ADD COLUMN requires_live_llm INTEGER NOT NULL DEFAULT 0;
