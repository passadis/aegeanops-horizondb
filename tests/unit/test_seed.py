"""The seed is deterministic, fictional, varied, and carries the demo-scenario fixtures."""
import re

import pytest

import aegean_seed as a

# Real names that must never appear (non-negotiable 1). Not exhaustive; a guard against obvious leaks.
DENYLIST = [
    "wärtsilä", "wartsila", "man energy", "caterpillar", "mtu", "rolls-royce", "abb", "kongsberg", "cummins",
    "minoan", "blue star", "attica", "anek", "hellenic seaways", "seajets", "superfast", "celestyal", "moby",
    "grimaldi", "stena", "dfds", "viking line", "tallink", "color line", "fjord line", "brittany", "p&o",
    "irish ferries", "piraeus", "rafina", "lavrio", "heraklion", "santorini", "mykonos", "naxos", "paros",
    "rhodes", "chania", "patras", "igoumenitsa", "corfu", "crete", "aegean airlines",
]
CODE = re.compile(r"^[A-Z0-9-]{2,20}$")


@pytest.fixture(scope="module")
def seed():
    return a.generate()


def test_deterministic(seed):
    assert a.generate().digest() == seed.digest()
    assert a.generate(seed=a.SEED + 1).digest() != seed.digest()


def test_sizes_within_approved_cap(seed):
    assert len(seed.reports) == a.N_REPORTS <= 1000
    assert len(seed.truth) == len(seed.reports)


def test_no_real_names(seed):
    names = [v.name for v in seed.vessels] + [s.name for s in seed.suppliers] + [v.engine_model for v in seed.vessels]
    names += [v.vessel_class for v in seed.vessels] + a.DEPOTS
    blob = " ".join(names + [r.transcript for r in seed.reports]).lower()
    hits = [d for d in DENYLIST if re.search(rf"\b{re.escape(d)}\b", blob)]
    assert hits == []


def test_codes_are_plain_identifiers(seed):
    codes = [x.supplier_code for x in seed.suppliers] + [v.vessel_code for v in seed.vessels]
    codes += [c.component_code for c in seed.components] + [p.part_no for p in seed.parts]
    assert all(CODE.match(c) for c in codes)


def test_referential_integrity(seed):
    parts = {p.part_no for p in seed.parts}
    assert {p for _, p in seed.component_parts} == parts
    assert all(a_ in parts and b in parts for a_, b in seed.substitutes)
    assert {p.supplier_code for p in seed.parts} <= {s.supplier_code for s in seed.suppliers}
    assert {s.part_no for s in seed.stock} == parts


def test_scenario_fixtures(seed):
    north = {s.part_no: s.qty_on_hand for s in seed.stock if s.depot == "Depot North"}
    total = {}
    for s in seed.stock:
        total[s.part_no] = total.get(s.part_no, 0) + s.qty_on_hand
    assert total["HP-4471"] == 0 and north["HP-4479"] == 3 and ("HP-4471", "HP-4479") in seed.substitutes  # substitute
    assert total["BR-6620"] == 1                                                                           # race
    rare = [r for r, t in zip(seed.reports, seed.truth) if t.error_code == "STG-417"]
    assert len(rare) == a.RARE_CODES["STG-417"] and all("STG-417" in r.transcript for r in rare)            # exact code
    assert sum("STG-417" in r.transcript for r in seed.reports) == len(rare)


def test_truth_matches_transcript(seed):
    for r, t in zip(seed.reports, seed.truth):
        assert r.seq == t.seq
        if t.error_code:
            assert t.error_code in r.transcript
        for p in t.part_numbers:
            assert p in r.transcript


def test_wording_varies(seed):
    texts = [r.transcript for r in seed.reports]
    assert len(set(texts)) == len(texts)
    openings = {" ".join(t.split()[:4]) for t in texts}
    assert len(openings) >= 50  # not one template repeated (CHALLENGE G: templated text clusters)


def test_severity_never_from_text(seed):
    assert {r.severity for r in seed.reports} == set(a.SEVERITY_WEIGHTS)
    assert not any(s in r.transcript.lower() for r in seed.reports for s in ("severity",))
