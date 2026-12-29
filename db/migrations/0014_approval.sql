-- The write boundary (ADR 0005, CHALLENGE E4): agents propose, a human decides, the API commits.
--
--   ops.record_decision(proposal, 'approve'|'reject', approver uuid)  -> approval id
--   ops.approve_and_reserve(proposal, approval)                        -> (work_order_id, reservation_id, depot)
--
-- Both are SECURITY DEFINER, owned by ops_owner (NOLOGIN), search_path pinned, EXECUTE to api_writer only (0015).
-- The approver is the Entra object ID of the human, taken by the API from a validated user token: never from a model,
-- a request body or a transcript. The database can't verify a JWT, so it enforces what it can see:
--   * the approver is not a service identity (ops.service_principals, kept by infra/hooks/map_identities.py);
--   * the approver is not the proposer (no self-approval);
--   * an approval is used once (no replay), and only for its own proposal;
--   * stock is reserved only if available, under a row lock (two approvals can't both take the last unit);
--   * reservation, work order, audit row and status changes commit together or not at all.
-- SQLSTATEs: 22023 bad argument, 42501 not allowed (service identity, self-approval), P0002 no such
-- proposal/approval, 55000 wrong state (not pending, approval used, rejected), 23514 insufficient stock.

SET LOCAL ROLE pipeline_owner;
GRANT SELECT ON ops.fault_reports TO ops_owner;                  -- work order takes the vessel from the fault
RESET ROLE;

SET LOCAL ROLE ops_owner;

-- Every non-human identity mapped into the database: the API's managed identity and the agents. Written by the
-- identity hook as the admin (via ops_owner); read only by the functions below.
CREATE TABLE IF NOT EXISTS ops.service_principals (
  role_name  text PRIMARY KEY,
  object_id  uuid NOT NULL UNIQUE,
  group_role text NOT NULL,
  mapped_at  timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON ops.service_principals FROM PUBLIC;

CREATE OR REPLACE FUNCTION ops.record_decision(p_proposal_id bigint, p_decision text, p_approver uuid)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $fn$
DECLARE
  v_prop     ops.repair_proposals%ROWTYPE;
  v_proposer uuid;
  v_id       bigint;
BEGIN
  IF p_proposal_id IS NULL OR p_approver IS NULL OR p_decision IS NULL OR p_decision NOT IN ('approve', 'reject') THEN
    RAISE EXCEPTION 'proposal, decision (approve|reject) and approver are required' USING ERRCODE = '22023';
  END IF;
  IF EXISTS (SELECT 1 FROM ops.service_principals WHERE object_id = p_approver) THEN
    RAISE EXCEPTION 'a service identity cannot decide on a proposal' USING ERRCODE = '42501';
  END IF;
  SELECT * INTO v_prop FROM ops.repair_proposals WHERE id = p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no proposal %', p_proposal_id USING ERRCODE = 'P0002';
  END IF;
  IF v_prop.status <> 'pending' THEN
    RAISE EXCEPTION 'proposal % is %, not pending', p_proposal_id, v_prop.status USING ERRCODE = '55000';
  END IF;
  SELECT object_id INTO v_proposer FROM ops.service_principals WHERE role_name = v_prop.proposed_by;
  IF p_approver::text = v_prop.proposed_by OR p_approver = v_proposer THEN
    RAISE EXCEPTION 'self-approval is not allowed' USING ERRCODE = '42501';
  END IF;

  INSERT INTO ops.approvals (proposal_id, decision, approved_by, used_at)
  VALUES (p_proposal_id, p_decision, p_approver::text, CASE WHEN p_decision = 'reject' THEN now() END)
  ON CONFLICT (proposal_id) DO NOTHING
  RETURNING id INTO v_id;
  IF v_id IS NULL THEN
    RAISE EXCEPTION 'proposal % already has a decision', p_proposal_id USING ERRCODE = '55000';
  END IF;
  IF p_decision = 'reject' THEN
    UPDATE ops.repair_proposals SET status = 'rejected' WHERE id = p_proposal_id;
  END IF;
  INSERT INTO ops.audit_log (actor, action, entity, entity_id, detail)
  VALUES (p_approver::text, p_decision, 'repair_proposal', p_proposal_id,
          jsonb_build_object('approval_id', v_id, 'via', session_user));
  RETURN v_id;
END
$fn$;

CREATE OR REPLACE FUNCTION ops.approve_and_reserve(p_proposal_id bigint, p_approval_id bigint)
RETURNS TABLE (work_order_id bigint, reservation_id bigint, depot text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $fn$
#variable_conflict use_column
DECLARE
  v_prop  ops.repair_proposals%ROWTYPE;
  v_appr  ops.approvals%ROWTYPE;
  v_depot text;
  v_res   bigint;
  v_wo    bigint;
BEGIN
  IF p_proposal_id IS NULL OR p_approval_id IS NULL THEN
    RAISE EXCEPTION 'proposal and approval are required' USING ERRCODE = '22023';
  END IF;
  SELECT * INTO v_prop FROM ops.repair_proposals WHERE id = p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no proposal %', p_proposal_id USING ERRCODE = 'P0002';
  END IF;
  SELECT * INTO v_appr FROM ops.approvals WHERE id = p_approval_id AND proposal_id = p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no approval % for proposal %', p_approval_id, p_proposal_id USING ERRCODE = 'P0002';
  END IF;
  IF v_appr.decision <> 'approve' THEN
    RAISE EXCEPTION 'proposal % was rejected', p_proposal_id USING ERRCODE = '55000';
  END IF;
  IF v_appr.used_at IS NOT NULL OR v_prop.status <> 'pending' THEN
    RAISE EXCEPTION 'approval % already used (proposal %)', p_approval_id, v_prop.status USING ERRCODE = '55000';
  END IF;
  -- Defence in depth: record_decision already refused these, but a row written any other way must not pass.
  IF EXISTS (SELECT 1 FROM ops.service_principals WHERE object_id::text = v_appr.approved_by)
     OR v_appr.approved_by = v_prop.proposed_by
     OR v_appr.approved_by = (SELECT object_id::text FROM ops.service_principals WHERE role_name = v_prop.proposed_by) THEN
    RAISE EXCEPTION 'approval % is not from an independent human', p_approval_id USING ERRCODE = '42501';
  END IF;

  -- Reserve where the most is available. The conditional UPDATE re-checks after waiting for a concurrent
  -- reservation's row lock (READ COMMITTED re-evaluates the WHERE), so the last unit goes to one approval only.
  UPDATE ops.inventory i
     SET qty_reserved = i.qty_reserved + v_prop.qty
   WHERE (i.part_no, i.depot) = (
           SELECT j.part_no, j.depot FROM ops.inventory j
            WHERE j.part_no = v_prop.part_no AND j.qty_on_hand - j.qty_reserved >= v_prop.qty
            ORDER BY j.qty_on_hand - j.qty_reserved DESC, j.depot LIMIT 1)
     AND i.qty_on_hand - i.qty_reserved >= v_prop.qty
  RETURNING i.depot INTO v_depot;
  IF v_depot IS NULL THEN
    RAISE EXCEPTION 'insufficient stock for % x %', v_prop.qty, v_prop.part_no USING ERRCODE = '23514';
  END IF;

  INSERT INTO ops.reservations (proposal_id, part_no, depot, qty)
  VALUES (p_proposal_id, v_prop.part_no, v_depot, v_prop.qty) RETURNING id INTO v_res;
  INSERT INTO ops.work_orders (proposal_id, fault_id, vessel_code, opened_by)
  SELECT p_proposal_id, f.id, f.vessel_code, v_appr.approved_by FROM ops.fault_reports f WHERE f.id = v_prop.fault_id
  RETURNING id INTO v_wo;
  UPDATE ops.approvals SET used_at = now() WHERE id = p_approval_id;
  UPDATE ops.repair_proposals SET status = 'approved' WHERE id = p_proposal_id;
  INSERT INTO ops.audit_log (actor, action, entity, entity_id, detail)
  VALUES (v_appr.approved_by, 'reserve', 'repair_proposal', p_proposal_id,
          jsonb_build_object('approval_id', p_approval_id, 'reservation_id', v_res, 'work_order_id', v_wo,
                             'part_no', v_prop.part_no, 'depot', v_depot, 'qty', v_prop.qty, 'via', session_user));
  RETURN QUERY SELECT v_wo, v_res, v_depot;
END
$fn$;

-- Proposals the API lists for the human. SECURITY INVOKER: api_writer has SELECT on both tables (0009).
CREATE OR REPLACE FUNCTION ops.list_proposals(p_status text DEFAULT 'pending', p_limit integer DEFAULT 50)
RETURNS TABLE (id bigint, fault_id bigint, vessel_code text, part_no text, qty integer, note text, proposed_by text,
               proposed_at timestamptz, status text)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $fn$
#variable_conflict use_column
BEGIN
  IF p_status NOT IN ('pending', 'approved', 'rejected', 'failed') OR p_limit NOT BETWEEN 1 AND 200 THEN
    RAISE EXCEPTION 'bad status or limit' USING ERRCODE = '22023';
  END IF;
  RETURN QUERY
  SELECT p.id, p.fault_id, f.vessel_code, p.part_no, p.qty, p.note, p.proposed_by, p.proposed_at, p.status
    FROM ops.repair_proposals p JOIN ops.fault_search f ON f.id = p.fault_id
   WHERE p.status = p_status ORDER BY p.proposed_at DESC LIMIT p_limit;
END
$fn$;

-- New functions are EXECUTE-able by PUBLIC by default. Revoke in the same transaction that creates them, so they
-- never exist callable by everyone; 0015 grants the API.
REVOKE ALL ON FUNCTION ops.record_decision(bigint, text, uuid), ops.approve_and_reserve(bigint, bigint),
                       ops.list_proposals(text, integer) FROM PUBLIC;
