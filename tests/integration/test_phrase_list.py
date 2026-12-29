"""ops.phrase_list (migration 0022): the voice intake's recognition hints come from the database, are code-shaped
or reference names, and only the API can read them. No model calls."""
import re

import pytest

from dbhelpers import DENIED, LIVE, as_role, one

pytestmark = pytest.mark.skipif(not LIVE, reason="needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")
CODE = re.compile(r"^[A-Z0-9]+(-[A-Z0-9]+)+$")


def test_api_gets_every_part_and_component(db):
    rows = as_role(db, "api_writer", "SELECT phrase, kind FROM ops.phrase_list()")
    assert isinstance(rows, list) and rows
    phrases = {p for p, _ in rows}
    assert {r[0] for r in db.execute("SELECT part_no FROM ops.parts").fetchall()} <= phrases
    assert {r[0] for r in db.execute("SELECT name FROM ops.components").fetchall()} <= phrases
    assert {"HP-4479", "BT-117", "STG-417"} <= phrases           # the codes the demo speaks
    assert len(phrases) == len(rows) <= 2000


def test_error_codes_are_code_shaped(db):
    rows = as_role(db, "api_writer", "SELECT phrase FROM ops.phrase_list() WHERE kind = 'error_code'")
    assert rows and all(CODE.match(p) and len(p) <= 20 for (p,) in rows)


@pytest.mark.parametrize("role", ["agent_read", "agent_propose"])
def test_agents_cannot_read_it(db, role):
    assert as_role(db, role, "SELECT * FROM ops.phrase_list()") == DENIED


def test_not_public_not_definer(db):
    assert not one(db, "SELECT has_function_privilege('public', 'ops.phrase_list()', 'EXECUTE')")[0]
    vol, definer = one(db, "SELECT provolatile, prosecdef FROM pg_proc WHERE oid = 'ops.phrase_list()'::regprocedure")
    assert vol == "s" and not definer
