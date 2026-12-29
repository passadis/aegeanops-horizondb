"""Milestone 4: the write boundary (ADR 0005) proven in the database, before the API or any agent uses it.

Each test runs the real call path by role: agent_propose proposes, api_writer records the human's decision and
commits. Everything rolls back, except the race test, which needs two committed approvals and two sessions; it
cleans up after itself as ops_owner. No model calls.
"""
import threading
import uuid
from contextlib import contextmanager

import psycopg
import pytest

import migrate
from dbhelpers import DENIED, HOST, LIVE, USER, one

pytestmark = pytest.mark.skipif(not LIVE, reason="needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")
NOT_FOUND, WRONG_STATE, NO_STOCK, BAD_ARG = "P0002", "55000", "23514", "22023"
LAST_UNIT = "BR-6620"  # seed: exactly 1 unit on hand across all depots


@contextmanager
def exactly_one_available(db, part):
    """Leave exactly one unit of `part` available, whatever the live demo has reserved since the seed, and put every
    depot's qty_reserved back afterwards. Runs as ops_owner; touches only this part's inventory rows."""
    rows = db.execute("SELECT depot, qty_on_hand, qty_reserved FROM ops.inventory WHERE part_no = %s ORDER BY depot",
                      (part,)).fetchall()
    target = next((d for d, on_hand, _ in rows if on_hand >= 1), None)
    assert target, f"{part} has nothing on hand"

    def set_reserved(values):
        with db.transaction():
            db.execute("SET LOCAL ROLE ops_owner")
            for depot, reserved in values:
                db.execute("UPDATE ops.inventory SET qty_reserved = %s WHERE part_no = %s AND depot = %s", (reserved, part, depot))
    set_reserved([(d, on_hand - 1 if d == target else on_hand) for d, on_hand, _ in rows])
    try:
        yield
    finally:
        set_reserved([(d, reserved) for d, _, reserved in rows])


def sqlstate(c, sql, params=()):
    """Run sql in a savepoint inside the caller's transaction; return rows or the SQLSTATE."""
    try:
        with c.transaction():
            cur = c.execute(sql, params)
            return cur.fetchall() if cur.description else []
    except psycopg.Error as e:
        return e.sqlstate


def role(c, r):
    c.execute("RESET ROLE")
    c.execute(f"SET ROLE {r}")


def propose(c, part_no="HP-4479", qty=1):
    role(c, "agent_propose")
    fid = 1
    return c.execute("SELECT ops.propose_repair(%s, %s, %s, 'test')", (fid, part_no, qty)).fetchone()[0]


def decide(c, pid, decision="approve", approver=None):
    role(c, "api_writer")
    return c.execute("SELECT ops.record_decision(%s, %s, %s)", (pid, decision, approver or uuid.uuid4())).fetchone()[0]


@pytest.fixture
def tx(db):
    with db.transaction(force_rollback=True):
        yield db
    db.execute("RESET ROLE")


def free_one_unit(tx, part="HP-4479"):
    """Inside the test's rolled-back transaction, make sure one unit of `part` is free: the live demo's approvals
    may have reserved the last one. The rollback undoes it."""
    tx.execute("SET LOCAL ROLE ops_owner")
    tx.execute("""UPDATE ops.inventory SET qty_reserved = qty_on_hand - 1
                   WHERE part_no = %s AND qty_on_hand >= 1 AND qty_on_hand - qty_reserved < 1
                     AND depot = (SELECT depot FROM ops.inventory WHERE part_no = %s AND qty_on_hand >= 1
                                   ORDER BY depot LIMIT 1)""", (part, part))
    tx.execute("RESET ROLE")


def test_happy_path_reserves_and_opens_work_order(tx):
    free_one_unit(tx)
    before = one(tx, "SELECT sum(qty_reserved) FROM ops.inventory WHERE part_no = 'HP-4479'")[0]
    pid = propose(tx)
    aid = decide(tx, pid)
    wo, res, depot = tx.execute("SELECT * FROM ops.approve_and_reserve(%s, %s)", (pid, aid)).fetchone()
    assert wo and res and depot
    tx.execute("RESET ROLE")
    assert one(tx, "SELECT sum(qty_reserved) FROM ops.inventory WHERE part_no = 'HP-4479'")[0] == before + 1
    assert one(tx, "SELECT status FROM ops.repair_proposals WHERE id = %s", (pid,))[0] == "approved"
    assert one(tx, "SELECT used_at IS NOT NULL FROM ops.approvals WHERE id = %s", (aid,))[0]
    assert one(tx, "SELECT count(*) FROM ops.audit_log WHERE entity_id = %s AND action = 'reserve'", (pid,))[0] == 1


def test_replayed_approval_is_refused(tx):
    free_one_unit(tx)
    pid = propose(tx)
    aid = decide(tx, pid)
    tx.execute("SELECT * FROM ops.approve_and_reserve(%s, %s)", (pid, aid))
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, %s)", (pid, aid)) == WRONG_STATE
    assert sqlstate(tx, "SELECT ops.record_decision(%s, 'approve', %s)", (pid, uuid.uuid4())) == WRONG_STATE


def test_approval_only_for_its_own_proposal(tx):
    p1, p2 = propose(tx), propose(tx)
    a1 = decide(tx, p1)
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, %s)", (p2, a1)) == NOT_FOUND
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, NULL)", (p2,)) == BAD_ARG


def test_rejected_proposal_cannot_be_reserved(tx):
    pid = propose(tx)
    aid = decide(tx, pid, "reject")
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, %s)", (pid, aid)) == WRONG_STATE
    tx.execute("RESET ROLE")
    assert one(tx, "SELECT status FROM ops.repair_proposals WHERE id = %s", (pid,))[0] == "rejected"


def test_self_approval_is_refused(tx):
    # The proposer here is this session's login role; list it as a service identity with a known object ID, then
    # try to approve with that same ID.
    pid = propose(tx)
    me, oid = one(tx, "SELECT session_user")[0], uuid.uuid4()
    role(tx, "ops_owner")
    tx.execute("INSERT INTO ops.service_principals VALUES (%s, %s, 'agent_propose') ON CONFLICT (role_name) "
               "DO UPDATE SET object_id = EXCLUDED.object_id", (me, oid))
    role(tx, "api_writer")
    assert sqlstate(tx, "SELECT ops.record_decision(%s, 'approve', %s)", (pid, oid)) == DENIED


def test_service_identity_cannot_approve(tx):
    pid = propose(tx)
    oid = uuid.uuid4()
    role(tx, "ops_owner")
    tx.execute("INSERT INTO ops.service_principals VALUES ('test-agent', %s, 'agent_read')", (oid,))
    role(tx, "api_writer")
    assert sqlstate(tx, "SELECT ops.record_decision(%s, 'approve', %s)", (pid, oid)) == DENIED
    # A row smuggled in another way is refused at commit time too.
    role(tx, "ops_owner")
    aid = tx.execute("INSERT INTO ops.approvals (proposal_id, decision, approved_by) VALUES (%s, 'approve', %s) "
                     "RETURNING id", (pid, str(oid))).fetchone()[0]
    role(tx, "api_writer")
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, %s)", (pid, aid)) == DENIED


@pytest.mark.parametrize("r", ["agent_propose", "agent_read"])
def test_agents_cannot_decide_or_commit(tx, r):
    pid = propose(tx)
    role(tx, r)
    assert sqlstate(tx, "SELECT ops.record_decision(%s, 'approve', %s)", (pid, uuid.uuid4())) == DENIED
    assert sqlstate(tx, "SELECT * FROM ops.approve_and_reserve(%s, 1)", (pid,)) == DENIED
    assert sqlstate(tx, "SELECT * FROM ops.list_proposals()") == DENIED
    assert sqlstate(tx, "SELECT count(*) FROM ops.service_principals") == DENIED
    assert sqlstate(tx, "UPDATE ops.repair_proposals SET status = 'approved' WHERE id = %s", (pid,)) == DENIED


def test_api_writer_has_no_direct_table_writes(tx):
    role(tx, "api_writer")
    for sql in ("UPDATE ops.inventory SET qty_reserved = qty_reserved + 1",
                "INSERT INTO ops.approvals (proposal_id, decision, approved_by) VALUES (1, 'approve', 'x')",
                "UPDATE ops.repair_proposals SET status = 'approved'",
                "INSERT INTO ops.service_principals VALUES ('x', gen_random_uuid(), 'api_writer')"):
        assert sqlstate(tx, sql) == DENIED, sql


def test_race_for_the_last_unit(db):
    """Two humans approve two proposals for the last BR-6620 at the same moment: exactly one reservation."""
    with exactly_one_available(db, LAST_UNIT):
        _race(db)


def _race(db):
    assert one(db, "SELECT sum(qty_on_hand - qty_reserved) FROM ops.inventory WHERE part_no = %s", (LAST_UNIT,))[0] == 1
    pids, aids = [], []
    try:
        for _ in range(2):
            with db.transaction():
                pids.append(propose(db, LAST_UNIT))
                aids.append(decide(db, pids[-1]))
            db.execute("RESET ROLE")
        a, b = migrate.connect(HOST, USER), migrate.connect(HOST, USER)
        results = {}
        a.execute("SET ROLE api_writer")
        a.execute("SELECT * FROM ops.approve_and_reserve(%s, %s)", (pids[0], aids[0]))  # holds the stock row lock

        def second():
            try:
                with b.transaction():
                    b.execute("SET LOCAL ROLE api_writer")
                    results["b"] = b.execute("SELECT * FROM ops.approve_and_reserve(%s, %s)", (pids[1], aids[1])).fetchall()
            except psycopg.Error as e:
                results["b"] = e.sqlstate

        t = threading.Thread(target=second)
        t.start()
        t.join(timeout=3)
        assert t.is_alive(), "second approval should wait for the first one's row lock"
        a.commit()
        t.join(timeout=30)
        assert results["b"] == NO_STOCK
        assert one(db, "SELECT count(*) FROM ops.reservations WHERE proposal_id = ANY(%s)", (pids,))[0] == 1
        assert one(db, "SELECT sum(qty_on_hand - qty_reserved) FROM ops.inventory WHERE part_no = %s", (LAST_UNIT,))[0] == 0
        a.close(), b.close()
    finally:
        db.execute("RESET ROLE")
        with db.transaction():
            db.execute("SET LOCAL ROLE ops_owner")
            db.execute("""UPDATE ops.inventory i SET qty_reserved = i.qty_reserved - r.qty FROM ops.reservations r
                           WHERE r.part_no = i.part_no AND r.depot = i.depot AND r.proposal_id = ANY(%s)""", (pids,))
            for t_ in ("ops.work_orders", "ops.reservations", "ops.approvals"):
                db.execute(f"DELETE FROM {t_} WHERE proposal_id = ANY(%s)", (pids,))
            db.execute("DELETE FROM ops.audit_log WHERE entity = 'repair_proposal' AND entity_id = ANY(%s)", (pids,))
            db.execute("DELETE FROM ops.repair_proposals WHERE id = ANY(%s)", (pids,))
