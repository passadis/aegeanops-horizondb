-- Extensions (all on the cluster allow list; preload list set by the parameter group).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_diskann;
CREATE EXTENSION IF NOT EXISTS pg_textsearch;
CREATE EXTENSION IF NOT EXISTS azure_ai;
CREATE EXTENSION IF NOT EXISTS pg_durable;
CREATE EXTENSION IF NOT EXISTS pg_cron;   -- cron.database_name = postgres
CREATE EXTENSION IF NOT EXISTS age;
