-- Cross-owner grants needed by later migrations (kept with the other grants, reviewed like code).
SET LOCAL ROLE ops_owner;
GRANT SELECT ON ops.components, ops.vessels TO pipeline_owner;   -- sink trigger, intake function
RESET ROLE;

SET LOCAL ROLE pipeline_owner;
GRANT REFERENCES ON ops.fault_reports TO ops_owner;              -- workflow tables point at faults
