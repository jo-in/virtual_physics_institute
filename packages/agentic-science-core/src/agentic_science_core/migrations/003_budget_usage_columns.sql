-- 003: Token usage and estimated USD cost columns on vpi_budget_ledger

ALTER TABLE vpi_budget_ledger ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vpi_budget_ledger ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vpi_budget_ledger ADD COLUMN estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0;
