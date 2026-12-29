-- Built after seeding (CHALLENGE C9, pg_textsearch performance notes). Owner: pipeline_owner (table owner).
-- DiskANN without spherical quantization: recommended only above ~1M rows.
SET LOCAL ROLE pipeline_owner;
CREATE INDEX IF NOT EXISTS fault_search_embedding_diskann ON ops.fault_search USING diskann (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS fault_search_transcript_bm25 ON ops.fault_search USING bm25 (transcript) WITH (text_config = 'english');
CREATE INDEX IF NOT EXISTS fault_search_vessel_class ON ops.fault_search (vessel_class);
CREATE INDEX IF NOT EXISTS fault_search_engine_model ON ops.fault_search (engine_model);
CREATE INDEX IF NOT EXISTS fault_search_severity ON ops.fault_search (severity);
CREATE INDEX IF NOT EXISTS fault_search_reported_at ON ops.fault_search (reported_at);
CREATE INDEX IF NOT EXISTS fault_search_component_code ON ops.fault_search (component_code);
CREATE INDEX IF NOT EXISTS fault_search_error_code ON ops.fault_search (error_code);
