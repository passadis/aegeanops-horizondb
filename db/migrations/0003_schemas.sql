REVOKE CREATE ON SCHEMA public FROM PUBLIC;

CREATE SCHEMA IF NOT EXISTS ops AUTHORIZATION ops_owner;
ALTER SCHEMA ops OWNER TO ops_owner;
CREATE SCHEMA IF NOT EXISTS eval AUTHORIZATION ops_owner;   -- seed ground truth; never granted to app or agents
ALTER SCHEMA eval OWNER TO ops_owner;

-- The pipeline creates its batch tables (ops._ai_batch_N) in the source schema.
GRANT USAGE, CREATE ON SCHEMA ops TO pipeline_owner;
