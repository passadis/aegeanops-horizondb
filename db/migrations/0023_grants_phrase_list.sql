-- Grants for ops.phrase_list (0022): the API only. Agents never upload audio. Reviewed like code.
SET LOCAL ROLE ops_owner;
REVOKE ALL ON FUNCTION ops.phrase_list() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.phrase_list() TO api_writer;
RESET ROLE;
