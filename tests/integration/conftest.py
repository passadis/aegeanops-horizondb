"""Live connection for the integration tests. Role checks use SET ROLE with membership granted
WITH INHERIT FALSE, SET TRUE, so the admin gains no privileges from it."""
import pytest

import migrate
from dbhelpers import APP_ROLES, HOST, LIVE, USER


@pytest.fixture(scope="session")
def db():
    if not LIVE:
        pytest.skip("needs AEGEANOPS_PGHOST and AEGEANOPS_PGUSER")
    c = migrate.connect(HOST, USER)
    c.autocommit = True
    for r in APP_ROLES:
        c.execute(f"GRANT {r} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE")
    yield c
    c.close()
