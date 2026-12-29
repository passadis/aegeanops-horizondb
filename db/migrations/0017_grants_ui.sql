-- Grants for the web UI's typed reads (0016). Reviewed like code. The API only: no agent role gets any of them, and
-- none of them writes. tests/integration/test_ui_reads.py proves each line.
SET LOCAL ROLE ops_owner;
REVOKE ALL ON FUNCTION ops.list_vessels(), ops.fault_detail(bigint), ops.recent_faults(integer, text), ops.desk_stats(),
                       ops.component_graph(text), ops.proposal_detail(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.list_vessels(), ops.fault_detail(bigint), ops.recent_faults(integer, text), ops.desk_stats(),
                          ops.component_graph(text), ops.proposal_detail(bigint) TO api_writer;
RESET ROLE;
