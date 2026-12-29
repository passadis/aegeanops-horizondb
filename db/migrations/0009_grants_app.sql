-- Least-privilege grants for the API and agent group roles. Reviewed like code.
SET LOCAL ROLE pipeline_owner;
REVOKE ALL ON FUNCTION ops.submit_fault_report(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.submit_fault_report(text, text, text) TO api_writer;
GRANT SELECT ON ops.fault_search TO api_writer, agent_read;
RESET ROLE;

SET LOCAL ROLE ops_owner;
GRANT USAGE ON SCHEMA ops TO api_writer, agent_read, agent_propose;
REVOKE ALL ON FUNCTION ops.propose_repair(bigint, text, integer, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.propose_repair(bigint, text, integer, text) TO agent_propose;
GRANT SELECT ON ops.suppliers, ops.vessels, ops.components, ops.parts, ops.component_parts, ops.part_substitutes,
                ops.inventory TO api_writer, agent_read;
GRANT SELECT ON ops.repair_proposals, ops.approvals, ops.reservations, ops.work_orders TO api_writer;
-- agent_propose deliberately gets no table grants (ADR 0005).
