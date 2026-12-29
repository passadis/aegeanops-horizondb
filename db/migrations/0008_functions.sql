-- Typed write functions (non-negotiable 4). search_path pinned; SECURITY DEFINER only where required.

-- Intake. SECURITY DEFINER owned by pipeline_owner so the on_change trigger, and so the durable run, executes as
-- pipeline_owner and not as the API's role (spike 3). vessel_class and engine_model come from ops.vessels: the
-- caller can't make them up.
SET LOCAL ROLE pipeline_owner;
CREATE OR REPLACE FUNCTION ops.submit_fault_report(p_vessel_code text, p_severity text, p_transcript text)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_id bigint;
BEGIN
  INSERT INTO ops.fault_reports (vessel_code, vessel_class, engine_model, severity, transcript, source)
  SELECT v.vessel_code, v.vessel_class, v.engine_model, p_severity, p_transcript, 'api'
    FROM ops.vessels v
   WHERE v.vessel_code = p_vessel_code
  RETURNING id INTO v_id;
  IF v_id IS NULL THEN
    RAISE EXCEPTION 'unknown vessel %', p_vessel_code USING ERRCODE = 'foreign_key_violation';
  END IF;
  RETURN v_id;
END $$;
RESET ROLE;

-- Agents propose (ADR 0005). session_user (the login role) is recorded, not anything the caller passes.
SET LOCAL ROLE ops_owner;
CREATE OR REPLACE FUNCTION ops.propose_repair(p_fault_id bigint, p_part_no text, p_qty integer, p_note text)
RETURNS bigint
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  INSERT INTO ops.repair_proposals (fault_id, part_no, qty, note, proposed_by)
  VALUES (p_fault_id, p_part_no, p_qty, left(coalesce(p_note, ''), 500), session_user)
  RETURNING id;
$$;
