-- Reference data, loaded deterministically from data/aegean_seed.py. Codes are restricted to [A-Z0-9-] so the
-- graph loader can never be handed anything but a plain identifier.
SET LOCAL ROLE ops_owner;

CREATE TABLE IF NOT EXISTS ops.suppliers (
  supplier_code  text PRIMARY KEY CHECK (supplier_code ~ '^[A-Z0-9-]{2,20}$'),
  name           text NOT NULL,
  lead_time_days integer NOT NULL CHECK (lead_time_days BETWEEN 0 AND 365)
);

CREATE TABLE IF NOT EXISTS ops.vessels (
  vessel_code  text PRIMARY KEY CHECK (vessel_code ~ '^[A-Z0-9-]{2,20}$'),
  name         text NOT NULL,
  vessel_class text NOT NULL,
  engine_model text NOT NULL
);

CREATE TABLE IF NOT EXISTS ops.components (
  component_code text PRIMARY KEY CHECK (component_code ~ '^[A-Z0-9-]{2,20}$'),
  name           text NOT NULL UNIQUE,
  system         text NOT NULL
);

CREATE TABLE IF NOT EXISTS ops.parts (
  part_no       text PRIMARY KEY CHECK (part_no ~ '^[A-Z0-9-]{2,20}$'),
  description   text NOT NULL,
  supplier_code text NOT NULL REFERENCES ops.suppliers,
  unit_cost     numeric(12, 2) NOT NULL CHECK (unit_cost >= 0)
);

CREATE TABLE IF NOT EXISTS ops.component_parts (
  component_code text NOT NULL REFERENCES ops.components,
  part_no        text NOT NULL REFERENCES ops.parts,
  PRIMARY KEY (component_code, part_no)
);

-- substitute_part_no can replace part_no (one direction).
CREATE TABLE IF NOT EXISTS ops.part_substitutes (
  part_no            text NOT NULL REFERENCES ops.parts,
  substitute_part_no text NOT NULL REFERENCES ops.parts,
  PRIMARY KEY (part_no, substitute_part_no),
  CHECK (part_no <> substitute_part_no)
);

CREATE TABLE IF NOT EXISTS ops.inventory (
  part_no      text NOT NULL REFERENCES ops.parts,
  depot        text NOT NULL,
  qty_on_hand  integer NOT NULL CHECK (qty_on_hand >= 0),
  qty_reserved integer NOT NULL DEFAULT 0 CHECK (qty_reserved >= 0),
  PRIMARY KEY (part_no, depot)
);
