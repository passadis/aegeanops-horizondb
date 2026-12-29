-- The phrase list for voice intake (milestone 5, spike 6): MAI-Transcribe-2.5 drops the hyphens in part numbers and
-- alarm codes unless they are in phraseList.phrases ("HP4479" vs "HP-4479"), and search_faults' exact-code ranker
-- only matches hyphenated tokens. So the API builds the list from the database on each voice upload: part numbers,
-- component names, vessel codes and names, and the error codes seen in enriched reports. Same rules as 0016:
-- SECURITY INVOKER (api_writer already has SELECT on these tables), STABLE, search_path pinned, nothing written.
-- error_code is pipeline-extracted (model output), so only values shaped like a code are returned: a crafted report
-- can add at most one code-shaped recognition hint, never free text. MAI-Transcribe-2.5 allows up to 10,000 words.
SET LOCAL ROLE ops_owner;

CREATE OR REPLACE FUNCTION ops.phrase_list()
RETURNS TABLE (phrase text, kind text)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
  SELECT DISTINCT ON (x.phrase) x.phrase, x.kind
    FROM (SELECT p.part_no AS phrase, 'part' AS kind, 1 AS o FROM ops.parts p
          UNION ALL SELECT s.error_code, 'error_code', 2 FROM ops.fault_search s
                     WHERE s.error_code ~ '^[A-Z0-9]+(-[A-Z0-9]+)+$' AND length(s.error_code) <= 20
          UNION ALL SELECT c.name, 'component', 3 FROM ops.components c
          UNION ALL SELECT v.vessel_code, 'vessel', 4 FROM ops.vessels v
          UNION ALL SELECT v.name, 'vessel', 4 FROM ops.vessels v) x
   ORDER BY x.phrase, x.o
   LIMIT 2000;
$fn$;

REVOKE ALL ON FUNCTION ops.phrase_list() FROM PUBLIC;
RESET ROLE;
