-- Grants for the write boundary (ADR 0005) and the parts agent's reads (milestone 4 approval, 2026-12-28).
-- Reviewed like code. tests/integration/test_approval.py proves each line.
SET LOCAL ROLE ops_owner;

-- Commit path: the API only. No agent group role gets EXECUTE on either function, nor any table grant on
-- inventory, reservations, work orders, approvals or service_principals.
REVOKE ALL ON FUNCTION ops.record_decision(bigint, text, uuid), ops.approve_and_reserve(bigint, bigint),
                       ops.list_proposals(text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.record_decision(bigint, text, uuid), ops.approve_and_reserve(bigint, bigint),
                          ops.list_proposals(text, integer) TO api_writer;

-- The parts agent (agent_propose) reads parts, suppliers, stock and the graph through the typed read functions so
-- it can propose a part that exists and is in stock. Still no search, no fault data, no write grant other than
-- EXECUTE ops.propose_repair (0009). The read functions are SECURITY INVOKER, hence the SELECTs.
GRANT SELECT ON ops.parts, ops.suppliers, ops.inventory TO agent_propose;
GRANT EXECUTE ON FUNCTION ops.part_availability(text), ops.part_options(text), ops.component_parts_graph(text)
  TO agent_propose;
RESET ROLE;

GRANT USAGE ON SCHEMA ag_catalog, parts_graph TO agent_propose;
GRANT SELECT ON ALL TABLES IN SCHEMA parts_graph TO agent_propose;
