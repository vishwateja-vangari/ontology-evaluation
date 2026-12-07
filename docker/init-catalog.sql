CREATE EXTENSION IF NOT EXISTS vector;

-- The headless backend reads model configuration from this frontend table.
CREATE SCHEMA IF NOT EXISTS frontend;
CREATE TABLE IF NOT EXISTS frontend.configurations (
    key text PRIMARY KEY,
    value text NOT NULL
);
