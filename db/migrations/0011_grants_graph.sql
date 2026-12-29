-- Graph reads for the API and search agents. Label tables exist from 0010, so these grants are complete.
GRANT USAGE ON SCHEMA ag_catalog, parts_graph TO api_writer, agent_read;
GRANT SELECT ON ALL TABLES IN SCHEMA parts_graph TO api_writer, agent_read;
