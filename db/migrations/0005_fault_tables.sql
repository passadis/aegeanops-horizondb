-- Pipeline source and sink, owned by pipeline_owner (ADR 0003). Every value we filter on is a real column on the
-- same table as the vector (BRIEF section 5, CHALLENGE C4/C8). severity comes from the API, never from extraction.
SET LOCAL ROLE pipeline_owner;

CREATE TABLE IF NOT EXISTS ops.fault_reports (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  vessel_code  text        NOT NULL,
  vessel_class text        NOT NULL,
  engine_model text        NOT NULL,
  severity     text        NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
  reported_at  timestamptz NOT NULL DEFAULT now(),
  transcript   text        NOT NULL CHECK (length(transcript) BETWEEN 10 AND 8000),
  source       text        NOT NULL DEFAULT 'api' CHECK (source IN ('api', 'seed')),
  updated_at   timestamptz NOT NULL DEFAULT clock_timestamp()   -- pipeline incremental_column
);

CREATE OR REPLACE FUNCTION ops.touch_updated_at() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS fault_reports_touch ON ops.fault_reports;
CREATE TRIGGER fault_reports_touch BEFORE UPDATE ON ops.fault_reports
  FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();

-- Sink: pre-created with a PK for on_conflict. Same-named columns are copied from the source by the pipeline.
CREATE TABLE IF NOT EXISTS ops.fault_search (
  id             bigint PRIMARY KEY,
  vessel_code    text,
  vessel_class   text,
  engine_model   text,
  severity       text,
  reported_at    timestamptz,
  transcript     text,
  source         text,
  updated_at     timestamptz,
  metadata       jsonb,
  embedding      vector(1536),
  -- extracted values promoted to real columns (filterable, indexable)
  component      text GENERATED ALWAYS AS (lower(nullif(btrim(metadata ->> 'component'), ''))) STORED,
  error_code     text GENERATED ALWAYS AS (upper(nullif(btrim(metadata ->> 'error_code'), ''))) STORED,
  component_code text,   -- set by trigger from ops.components; NULL when the extracted name matches none
  indexed_at     timestamptz DEFAULT clock_timestamp()
);

-- Links a fault to a component (BRIEF section 5: "use extraction only to link a fault to a component").
-- Never raises: a failed lookup leaves component_code NULL rather than failing the pipeline's sink write.
CREATE OR REPLACE FUNCTION ops.fault_search_link_component() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  SELECT c.component_code INTO NEW.component_code
    FROM ops.components c
   WHERE lower(c.name) = lower(btrim(NEW.metadata ->> 'component'));
  RETURN NEW;
EXCEPTION WHEN OTHERS THEN
  NEW.component_code := NULL;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS fault_search_link ON ops.fault_search;
CREATE TRIGGER fault_search_link BEFORE INSERT OR UPDATE OF metadata ON ops.fault_search
  FOR EACH ROW EXECUTE FUNCTION ops.fault_search_link_component();
