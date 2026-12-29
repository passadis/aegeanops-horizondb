-- Proposal -> approval -> reservation + work order (ADR 0005). Only tables here; approve_and_reserve() is milestone 4.
SET LOCAL ROLE ops_owner;

CREATE TABLE IF NOT EXISTS ops.repair_proposals (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fault_id    bigint NOT NULL REFERENCES ops.fault_reports (id),
  part_no     text   NOT NULL REFERENCES ops.parts,
  qty         integer NOT NULL CHECK (qty BETWEEN 1 AND 10),
  note        text   NOT NULL DEFAULT '' CHECK (length(note) <= 500),
  proposed_by text   NOT NULL,                 -- session_user of the proposing identity
  proposed_at timestamptz NOT NULL DEFAULT now(),
  status      text   NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'failed'))
);

CREATE TABLE IF NOT EXISTS ops.approvals (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  proposal_id bigint NOT NULL UNIQUE REFERENCES ops.repair_proposals,
  decision    text   NOT NULL CHECK (decision IN ('approve', 'reject')),
  approved_by text   NOT NULL,                 -- the authenticated human, recorded by the API
  approved_at timestamptz NOT NULL DEFAULT now(),
  used_at     timestamptz                      -- set when approve_and_reserve consumes it (no replay)
);

CREATE TABLE IF NOT EXISTS ops.reservations (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  proposal_id bigint NOT NULL UNIQUE REFERENCES ops.repair_proposals,
  part_no     text   NOT NULL,
  depot       text   NOT NULL,
  qty         integer NOT NULL CHECK (qty > 0),
  reserved_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (part_no, depot) REFERENCES ops.inventory (part_no, depot)
);

CREATE TABLE IF NOT EXISTS ops.work_orders (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  proposal_id bigint NOT NULL UNIQUE REFERENCES ops.repair_proposals,
  fault_id    bigint NOT NULL REFERENCES ops.fault_reports (id),
  vessel_code text   NOT NULL REFERENCES ops.vessels,
  status      text   NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'closed', 'cancelled')),
  opened_by   text   NOT NULL,
  opened_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops.audit_log (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at        timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor     text NOT NULL,
  action    text NOT NULL,
  entity    text NOT NULL,
  entity_id bigint,
  detail    jsonb NOT NULL DEFAULT '{}'::jsonb
);

-- Seed ground truth for evaluating extraction. Never granted to the API or agents.
CREATE TABLE IF NOT EXISTS eval.fault_truth (
  fault_id       bigint PRIMARY KEY REFERENCES ops.fault_reports (id),
  component_code text   NOT NULL,
  error_code     text   NOT NULL,          -- '' when the code was not spoken
  part_numbers   text[] NOT NULL
);

CREATE TABLE IF NOT EXISTS eval.seed_runs (
  digest     text PRIMARY KEY,
  seed       integer NOT NULL,
  n_reports  integer NOT NULL,
  loaded_at  timestamptz NOT NULL DEFAULT now()
);
