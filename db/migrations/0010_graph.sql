-- Apache AGE graph: Component -USES-> Part -SUBSTITUTED_BY-> Part, Part -SUPPLIED_BY-> Supplier.
-- Loaded deterministically from the relational tables by data/load.py (BRIEF section 5, CHALLENGE D1).
-- Created as the migration principal: create_graph needs to create a schema.
-- AGE resolves its own operator classes (graphid_ops) through search_path, so ag_catalog must be on it, even with
-- schema-qualified calls. Without it: operator class "graphid_ops" does not exist for access method "btree" (BLOG_NOTES).
-- AGE 1.8.1 here: create_graph(name), create_vlabel/create_elabel(cstring, cstring); text needs explicit casts.
SET LOCAL search_path = ag_catalog, "$user", public;
DO $$
DECLARE
  g_id oid;
  lbl  text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM ag_catalog.ag_graph WHERE name = 'parts_graph') THEN
    PERFORM ag_catalog.create_graph('parts_graph'::name);
  END IF;
  SELECT graphid INTO g_id FROM ag_catalog.ag_graph WHERE name = 'parts_graph';
  FOREACH lbl IN ARRAY ARRAY['Component', 'Part', 'Supplier'] LOOP
    IF NOT EXISTS (SELECT 1 FROM ag_catalog.ag_label WHERE graph = g_id AND name = lbl) THEN
      PERFORM ag_catalog.create_vlabel('parts_graph'::cstring, lbl::cstring);
    END IF;
  END LOOP;
  FOREACH lbl IN ARRAY ARRAY['USES', 'SUBSTITUTED_BY', 'SUPPLIED_BY'] LOOP
    IF NOT EXISTS (SELECT 1 FROM ag_catalog.ag_label WHERE graph = g_id AND name = lbl) THEN
      PERFORM ag_catalog.create_elabel('parts_graph'::cstring, lbl::cstring);
    END IF;
  END LOOP;
END $$;
