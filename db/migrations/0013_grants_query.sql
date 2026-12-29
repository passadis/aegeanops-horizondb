-- Read functions: EXECUTE for the API and the read agent only. agent_propose stays EXECUTE-on-propose_repair only
-- (ADR 0005). The functions are SECURITY INVOKER, so each caller also needs SELECT on what they read; agent_read and
-- api_writer already have it (0009, 0011).
REVOKE EXECUTE ON FUNCTION
  ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer),
  ops.faults_by_error_code(text, integer),
  ops.part_availability(text),
  ops.part_options(text),
  ops.component_parts_graph(text)
FROM PUBLIC;

GRANT EXECUTE ON FUNCTION
  ops.search_faults(text, integer, text, text, text[], timestamptz, text, vector, integer),
  ops.faults_by_error_code(text, integer),
  ops.part_availability(text),
  ops.part_options(text),
  ops.component_parts_graph(text)
TO api_writer, agent_read;
