"""API token validation (no network): a human's delegated token passes; app-only, wrong audience, wrong tenant,
missing scope, expired and unsigned tokens are refused. Also: request bodies can't carry an approver."""
import pathlib
import sys
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "app" / "api"))
from aegeanops_api import auth, models  # noqa: E402

TENANT, CLIENT = str(uuid.uuid4()), str(uuid.uuid4())
S = auth.Settings(TENANT, CLIENT)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(**over):
    now = int(time.time())
    claims = {"iss": S.issuer, "aud": CLIENT, "tid": TENANT, "oid": str(uuid.uuid4()), "iat": now, "nbf": now,
              "exp": now + 600, "scp": "Faults.ReadWrite", "preferred_username": "duty.engineer@example.invalid"}
    claims.update(over)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, KEY, algorithm="RS256")


def check(t):
    return auth.validate(t, S, key=KEY.public_key())


def test_human_delegated_token_passes():
    oid = str(uuid.uuid4())
    assert str(check(token(oid=oid)).oid) == oid


def test_api_uri_audience_passes():
    assert check(token(aud=f"api://{CLIENT}"))


@pytest.mark.parametrize("over,err", [
    ({"scp": None, "roles": ["x"], "idtyp": "app"}, PermissionError),
    ({"idtyp": "app"}, PermissionError),
    ({"scp": "User.Read"}, PermissionError),
    ({"aud": str(uuid.uuid4())}, jwt.InvalidAudienceError),
    ({"iss": "https://login.microsoftonline.com/other/v2.0"}, jwt.InvalidIssuerError),
    ({"exp": int(time.time()) - 10}, jwt.ExpiredSignatureError),
    ({"oid": None}, jwt.MissingRequiredClaimError),
])
def test_refused(over, err):
    with pytest.raises(err):
        check(token(**over))


def test_other_tenant_refused_even_with_our_issuer_string():
    with pytest.raises(PermissionError):
        check(token(tid=str(uuid.uuid4())))


def test_wrong_key_refused():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    t = jwt.encode({"iss": S.issuer, "aud": CLIENT}, other, algorithm="RS256")
    with pytest.raises(jwt.InvalidSignatureError):
        check(t)


def test_unsigned_token_refused():
    t = jwt.encode({"iss": S.issuer, "aud": CLIENT}, None, algorithm="none")
    with pytest.raises(jwt.InvalidTokenError):
        check(t)


def test_bodies_are_strict():
    with pytest.raises(ValueError):
        models.Decision(reason="ok", approved_by="someone-else")       # the approver comes from the token only
    with pytest.raises(ValueError):
        models.FaultIn(vessel_code="AV-01", severity="urgent", transcript="engine room flooding badly")
    with pytest.raises(ValueError):
        models.FaultIn(vessel_code="AV-01; DROP TABLE x", severity="low", transcript="engine room flooding badly")
    assert models.FaultIn(vessel_code="AV-01", severity="low", transcript="  bow thruster oil leak  ").transcript == "bow thruster oil leak"
