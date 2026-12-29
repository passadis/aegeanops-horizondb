"""Deterministic synthetic seed for AegeanOps. Fictional only: no real company, vessel, port, person or supplier names (enforced by tests/unit/test_seed.py).

Everything here is invented: vessel names, engine makers, suppliers, part numbers, error codes and depots.
`generate(seed)` returns plain dataclass rows; `data/load.py` writes them to HorizonDB.

Scenario fixtures (BRIEF section 7) are built in on purpose:
  - substitute: part HP-4471 (bow thruster pump seal kit) has 0 in stock, its substitute HP-4479 has 3;
  - race: part BR-6620 (alternator drive-end bearing) has exactly 1 in stock;
  - exact code: error code STG-417 appears only in a few reports whose wording is vague, so vector search alone
    ranks them poorly while BM25 on the literal code finds them.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
from dataclasses import asdict, dataclass, field

SEED = 20261228
N_REPORTS = 1000

# ---------------------------------------------------------------- vocabulary (all invented)

SUPPLIERS = [
    ("SUP-01", "Halyard Marine Spares", 5),
    ("SUP-02", "Orsa Powertrain Parts", 9),
    ("SUP-03", "Calverin Hydraulics", 7),
    ("SUP-04", "Brennick Electrical Marine", 6),
    ("SUP-05", "Tessaly Seals and Bearings", 4),
    ("SUP-06", "Morvane Pumps", 8),
    ("SUP-07", "Quillon Filtration", 3),
    ("SUP-08", "Ardent Deck Machinery", 12),
]

# class -> engine model (engine makers Halyard and Orsa are fictional, as in spike 3)
VESSEL_CLASSES = {
    "Kymata-class RoPax": "Halyard V12-450",
    "Meltemi-class fast ferry": "Orsa W16-600",
    "Thalassa-class RoRo": "Orsa W8-280",
    "Nesos-class day ferry": "Halyard L6-320",
}

VESSELS = [
    ("AV-01", "Velmora", "Kymata-class RoPax"),
    ("AV-02", "Strathen", "Kymata-class RoPax"),
    ("AV-03", "Ondessa", "Kymata-class RoPax"),
    ("AV-04", "Kalirra", "Meltemi-class fast ferry"),
    ("AV-05", "Seravo", "Meltemi-class fast ferry"),
    ("AV-06", "Mirelle Dawn", "Meltemi-class fast ferry"),
    ("AV-07", "Torvane", "Thalassa-class RoRo"),
    ("AV-08", "Quessant Bay", "Thalassa-class RoRo"),
    ("AV-09", "Ilvara", "Nesos-class day ferry"),
    ("AV-10", "Corrin Star", "Nesos-class day ferry"),
    ("AV-11", "Pellaro", "Nesos-class day ferry"),
    ("AV-12", "Astrelle", "Nesos-class day ferry"),
]

DEPOTS = ["Depot North", "Depot South"]

# component_code, canonical name, system, aliases used in speech, error codes {code: symptom variants}
COMPONENTS = [
    ("BT", "bow thruster", "manoeuvring", ["bow thruster", "forward thruster", "BT unit", "thruster up front"], {
        "BT-117": ["hydraulic oil leak at the pump flange", "oil weeping from the hydraulic pump flange", "puddle of hydraulic oil under the thruster pump"],
        "BT-204": ["thruster not responding to bridge commands", "no response when the bridge gives thrust", "thruster ignores the joystick"],
        "BT-310": ["high vibration at full pitch", "heavy shaking when we go to full pitch", "vibration alarm at maximum pitch"],
    }),
    ("ME-TC", "main engine turbocharger", "propulsion", ["turbocharger", "main engine turbo", "turbo on the main engine", "TC"], {
        "ME-TC-12": ["surging at high load", "turbo surging when we load up", "compressor surge above eighty percent load"],
        "ME-TC-31": ["oil leaking from the turbo bearing housing", "lube oil around the turbo bearing casing", "turbo bearing housing is wet with oil"],
    }),
    ("ME-FI", "main engine fuel injection", "propulsion", ["fuel injection", "injectors", "fuel injector on the main engine", "injection system"], {
        "ME-EXH-03": ["high exhaust temperature deviation on cylinder 3", "cylinder three exhaust running hot", "exhaust temp on number three way above the others"],
        "ME-FI-08": ["injector nozzle dribbling", "black smoke and a dribbling injector", "injector not atomising, smoke at the funnel"],
    }),
    ("ME-CW", "main engine cooling water", "propulsion", ["jacket water", "main engine cooling", "HT cooling water", "cooling water system"], {
        "ME-CW-05": ["high jacket water temperature", "HT water temperature creeping up", "jacket water temp alarm"],
        "ME-CW-14": ["cooling water pump seal leak", "water spraying from the cooling pump seal", "seal on the HT pump leaking"],
    }),
    ("GEN", "alternator", "electrical", ["alternator", "generator", "genset number two", "aux generator"], {
        "GEN2-BRG": ["bearing temperature alarm", "drive end bearing running hot", "bearing temp high on the alternator"],
        "GEN-AVR4": ["voltage hunting", "voltage swinging up and down", "AVR not holding voltage"],
    }),
    ("STB", "stabiliser fin", "hull", ["stabiliser", "stabilizer fin", "port fin", "fin stabiliser"], {
        "STB-22": ["fin not retracting fully", "fin won't house completely", "stabiliser stuck partly out"],
        "STB-40": ["fin angle feedback error", "fin position reading jumps around", "fin angle sensor fault"],
    }),
    ("RMP", "stern ramp hydraulics", "cargo access", ["stern ramp", "ramp hydraulics", "car deck ramp", "ramp"], {
        "RMP-P2": ["slow ramp lowering, pressure drops to 140 bar", "ramp coming down slowly with low pressure", "ramp pressure falls off while lowering"],
        "RMP-L7": ["ramp locking pin not engaging", "lock pins won't go in on the ramp", "ramp lock indicator stays red"],
    }),
    ("STG", "steering gear", "manoeuvring", ["steering gear", "steering", "rudder actuator", "steering motor"], {
        "STG-FB4": ["rudder angle feedback mismatch", "rudder indicator disagrees with the actual angle", "feedback on the rudder doesn't match"],
        "STG-417": ["something odd with steering", "steering feels a bit off", "not happy with how the steering behaves"],
    }),
    ("SEP", "fuel separator", "fuel", ["fuel separator", "purifier", "HFO separator", "separator"], {
        "SEP-DSC": ["sludge discharge failure", "separator not discharging sludge", "no sludge discharge on the purifier"],
        "SEP-VIB": ["separator vibration high", "purifier shaking badly", "vibration trip on the separator"],
    }),
    ("STP", "sewage treatment unit", "hotel", ["sewage plant", "sewage treatment unit", "STP", "black water plant"], {
        "STP-OC1": ["blower tripping on overcurrent", "aeration blower keeps tripping", "blower motor overcurrent trip"],
    }),
    ("HVAC", "accommodation HVAC", "hotel", ["air conditioning", "HVAC", "AC plant", "accommodation air handling"], {
        "HVAC-C3": ["compressor short cycling", "AC compressor cycling on and off", "chiller compressor short cycling"],
        "HVAC-F1": ["supply fan belt slipping", "squealing belt on the supply fan", "fan belt slipping in the air handler"],
    }),
    ("FWG", "fresh water generator", "hotel", ["fresh water generator", "evaporator", "FWG", "watermaker"], {
        "FWG-SAL": ["high salinity alarm", "salinity too high in the product water", "salinometer alarm on the FWG"],
    }),
    ("FIRE", "fire pump", "safety", ["fire pump", "emergency fire pump", "main fire pump"], {
        "FIRE-P1": ["fire pump not building pressure", "low pressure on the fire main", "fire pump runs but no pressure"],
    }),
    ("BALL", "ballast pump", "hull", ["ballast pump", "ballast system", "ballast pump number one"], {
        "BALL-M2": ["ballast pump motor overheating", "ballast motor hot to the touch", "thermal trip on the ballast pump motor"],
    }),
    ("AIR", "starting air compressor", "propulsion", ["starting air compressor", "air compressor", "start air compressor"], {
        "AIR-V5": ["compressor valve knocking", "knocking from the compressor valves", "valve chatter on the air compressor"],
        "AIR-PR": ["slow to build starting air pressure", "air bottles filling slowly", "starting air pressure building slowly"],
    }),
    ("SHAFT", "stern tube seal", "propulsion", ["stern tube seal", "shaft seal", "stern seal", "propeller shaft seal"], {
        "SHAFT-L3": ["oil leak at the stern tube seal", "stern tube oil level dropping", "oil sheen aft near the shaft seal"],
    }),
]

# part_no, description, component_code, supplier_code, unit_cost
PARTS = [
    ("HP-4471", "bow thruster pump seal kit", "BT", "SUP-03", 380.0),
    ("HP-4479", "bow thruster pump seal kit, uprated", "BT", "SUP-05", 455.0),
    ("HP-4480", "bow thruster hydraulic pump", "BT", "SUP-03", 7420.0),
    ("BT-CB12", "thruster control board", "BT", "SUP-04", 1890.0),
    ("BT-BRG2", "thruster gearbox bearing", "BT", "SUP-05", 960.0),
    ("TC-0210", "turbocharger bearing set", "ME-TC", "SUP-02", 2140.0),
    ("TC-0215", "turbocharger nozzle ring", "ME-TC", "SUP-02", 3380.0),
    ("TC-0218", "turbocharger bearing set, alternative", "ME-TC", "SUP-05", 2290.0),
    ("FI-3301", "fuel injector nozzle", "ME-FI", "SUP-02", 510.0),
    ("FI-3302", "fuel injector complete", "ME-FI", "SUP-02", 1720.0),
    ("FI-3390", "exhaust thermocouple", "ME-FI", "SUP-04", 140.0),
    ("CW-1150", "HT cooling pump mechanical seal", "ME-CW", "SUP-06", 610.0),
    ("CW-1152", "HT cooling pump mechanical seal, alternative", "ME-CW", "SUP-05", 575.0),
    ("CW-1160", "jacket water thermostat element", "ME-CW", "SUP-06", 260.0),
    ("BR-6620", "alternator drive-end bearing", "GEN", "SUP-05", 820.0),
    ("BR-6621", "alternator non-drive-end bearing", "GEN", "SUP-05", 640.0),
    ("AVR-220", "automatic voltage regulator", "GEN", "SUP-04", 2310.0),
    ("SF-0912", "stabiliser fin housing seal", "STB", "SUP-05", 730.0),
    ("SF-0913", "stabiliser fin actuator valve", "STB", "SUP-03", 1540.0),
    ("SF-0940", "fin angle sensor", "STB", "SUP-04", 420.0),
    ("HV-3310", "ramp hydraulic directional valve", "RMP", "SUP-03", 1280.0),
    ("HV-3315", "ramp hydraulic directional valve, alternative", "RMP", "SUP-08", 1350.0),
    ("RL-7700", "ramp locking pin actuator", "RMP", "SUP-08", 990.0),
    ("SG-4100", "rudder feedback unit", "STG", "SUP-04", 1160.0),
    ("SG-4105", "steering pump", "STG", "SUP-03", 4870.0),
    ("SP-1145", "separator bowl seal ring set", "SEP", "SUP-07", 310.0),
    ("SP-1150", "separator operating water valve", "SEP", "SUP-07", 520.0),
    ("BL-2208", "aeration blower motor", "STP", "SUP-04", 1460.0),
    ("AC-5520", "HVAC compressor contactor", "HVAC", "SUP-04", 180.0),
    ("AC-5531", "supply fan belt set", "HVAC", "SUP-07", 65.0),
    ("FW-8810", "salinometer probe", "FWG", "SUP-07", 290.0),
    ("FP-2001", "fire pump impeller", "FIRE", "SUP-06", 1120.0),
    ("BP-3020", "ballast pump motor", "BALL", "SUP-06", 3950.0),
    ("AC-7040", "compressor valve plate set", "AIR", "SUP-02", 470.0),
    ("AC-7045", "compressor valve plate set, alternative", "AIR", "SUP-06", 445.0),
    ("ST-9001", "stern tube lip seal set", "SHAFT", "SUP-05", 2680.0),
]

# part -> substitute (one direction: the substitute can replace the part)
SUBSTITUTES = [
    ("HP-4471", "HP-4479"),
    ("TC-0210", "TC-0218"),
    ("CW-1150", "CW-1152"),
    ("HV-3310", "HV-3315"),
    ("AC-7040", "AC-7045"),
]

FIXED_STOCK = {"HP-4471": 0, "HP-4479": 3, "BR-6620": 1}

# error code -> parts typically involved
CODE_PARTS = {
    "BT-117": ["HP-4471", "HP-4480"], "BT-204": ["BT-CB12"], "BT-310": ["BT-BRG2"],
    "ME-TC-12": ["TC-0215"], "ME-TC-31": ["TC-0210"], "ME-EXH-03": ["FI-3301", "FI-3390"], "ME-FI-08": ["FI-3301", "FI-3302"],
    "ME-CW-05": ["CW-1160"], "ME-CW-14": ["CW-1150"], "GEN2-BRG": ["BR-6620"], "GEN-AVR4": ["AVR-220"],
    "STB-22": ["SF-0912", "SF-0913"], "STB-40": ["SF-0940"], "RMP-P2": ["HV-3310"], "RMP-L7": ["RL-7700"],
    "STG-FB4": ["SG-4100"], "STG-417": ["SG-4105"], "SEP-DSC": ["SP-1145", "SP-1150"], "SEP-VIB": ["SP-1145"],
    "STP-OC1": ["BL-2208"], "HVAC-C3": ["AC-5520"], "HVAC-F1": ["AC-5531"], "FWG-SAL": ["FW-8810"],
    "FIRE-P1": ["FP-2001"], "BALL-M2": ["BP-3020"], "AIR-V5": ["AC-7040"], "AIR-PR": ["AC-7040"], "SHAFT-L3": ["ST-9001"],
}

RARE_CODES = {"STG-417": 4}  # exact-code scenario: only this many reports

ROLES = ["Chief engineer", "Second engineer", "Third engineer", "Motorman", "Electrician", "Duty engineer"]
PLACES = ["from the engine control room", "from the engine room", "down in the steering flat", "from the bow thruster room",
          "from the car deck", "on the bridge wing", "from the purifier room", ""]
OPENERS = [
    "{role} here {place}.", "This is the {role_l} {place}.", "{role} reporting {place}.", "Okay, {role_l} speaking {place}.",
    "Report from the {role_l}.", "Hi, {role_l} {place}, logging a fault.", "{role}, {vessel}, {place}.",
]
BODIES = [
    "The {alias} shows {symptom}.",
    "We have {symptom} on the {alias}.",
    "{symptom_cap} on the {alias} since the start of the watch.",
    "Noticed {symptom} on the {alias} during rounds.",
    "Problem with the {alias}: {symptom}.",
    "{alias_cap} is giving us trouble, {symptom}.",
    "Again the {alias}. {symptom_cap}.",
]
CODE_PHRASES = ["Alarm code {code}.", "Panel shows {code}.", "We got code {code} on the alarm list.", "Fault code is {code}.",
                "Alarm {code} came up.", "{code} on the monitoring system."]
PART_PHRASES = ["Suspect part {parts}.", "Probably needs {parts}.", "I think we need {parts}.", "Check stock for {parts}.",
                "Last time it was {parts}."]
NOISE = ["", "", "", "Sorry, it's loud down here.", "Can barely hear myself over the gensets.", "Will update after the next check.",
         "We're monitoring it.", "Running on the standby unit for now.", "Not urgent yet but getting worse.", "Bridge is informed."]
SEVERITY_WEIGHTS = {"low": 30, "medium": 40, "high": 22, "critical": 8}


@dataclass(frozen=True)
class Supplier:
    supplier_code: str
    name: str
    lead_time_days: int


@dataclass(frozen=True)
class Vessel:
    vessel_code: str
    name: str
    vessel_class: str
    engine_model: str


@dataclass(frozen=True)
class Component:
    component_code: str
    name: str
    system: str


@dataclass(frozen=True)
class Part:
    part_no: str
    description: str
    supplier_code: str
    unit_cost: float


@dataclass(frozen=True)
class Stock:
    part_no: str
    depot: str
    qty_on_hand: int


@dataclass(frozen=True)
class FaultReport:
    seq: int
    vessel_code: str
    vessel_class: str
    engine_model: str
    severity: str
    reported_at: dt.datetime
    transcript: str


@dataclass(frozen=True)
class Truth:
    seq: int
    component_code: str
    error_code: str  # "" when the code is not spoken
    part_numbers: tuple[str, ...]  # only parts actually spoken


@dataclass
class Seed:
    suppliers: list[Supplier] = field(default_factory=list)
    vessels: list[Vessel] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    component_parts: list[tuple[str, str]] = field(default_factory=list)
    substitutes: list[tuple[str, str]] = field(default_factory=list)
    stock: list[Stock] = field(default_factory=list)
    reports: list[FaultReport] = field(default_factory=list)
    truth: list[Truth] = field(default_factory=list)

    def digest(self) -> str:
        """Stable content hash, recorded with every load so a run can be tied to its exact data."""
        def enc(o):
            return o.isoformat() if isinstance(o, dt.datetime) else str(o)
        blob = json.dumps({k: [asdict(x) if hasattr(x, "__dataclass_fields__") else x for x in v]
                           for k, v in self.__dict__.items()}, default=enc, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _transcript(rng: random.Random, vessel: Vessel, comp, code: str, say_code: bool, parts: list[str]) -> str:
    _, _, _, aliases, codes = comp
    role = rng.choice(ROLES)
    place = rng.choice(PLACES)
    symptom = rng.choice(codes[code])
    alias = rng.choice(aliases)
    out = [rng.choice(OPENERS).format(role=role, role_l=role.lower(), place=place, vessel=vessel.name).replace("  ", " ").replace(" .", ".").replace(" ,", ",")]
    out.append(rng.choice(BODIES).format(alias=alias, alias_cap=_cap(alias), symptom=symptom, symptom_cap=_cap(symptom)))
    if say_code:
        out.append(rng.choice(CODE_PHRASES).format(code=code))
    if parts:
        out.append(rng.choice(PART_PHRASES).format(parts=" and ".join(parts)))
    noise = rng.choice(NOISE)
    if noise:
        out.append(noise)
    return " ".join(out)


def generate(seed: int = SEED, n_reports: int = N_REPORTS) -> Seed:
    rng = random.Random(seed)
    s = Seed()
    s.suppliers = [Supplier(*x) for x in SUPPLIERS]
    s.vessels = [Vessel(code, name, cls, VESSEL_CLASSES[cls]) for code, name, cls in VESSELS]
    s.components = [Component(c[0], c[1], c[2]) for c in COMPONENTS]
    s.parts = [Part(p[0], p[1], p[3], p[4]) for p in PARTS]
    s.component_parts = [(p[2], p[0]) for p in PARTS]
    s.substitutes = list(SUBSTITUTES)
    for p in PARTS:
        for depot in DEPOTS:
            if p[0] in FIXED_STOCK:
                qty = FIXED_STOCK[p[0]] if depot == DEPOTS[0] else 0
            else:
                qty = rng.randint(0, 8)
            s.stock.append(Stock(p[0], depot, qty))

    # Weighted (component, code) pool, rare codes excluded and placed explicitly.
    pool = [(comp, code) for comp in COMPONENTS for code in comp[4] if code not in RARE_CODES]
    weights = [rng.uniform(0.5, 3.0) for _ in pool]
    rare = [(comp, code) for comp in COMPONENTS for code in comp[4] if code in RARE_CODES for _ in range(RARE_CODES[code])]
    picks = rng.choices(pool, weights=weights, k=n_reports - len(rare)) + rare
    rng.shuffle(picks)

    start = dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc)
    span_s = int((dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc) - start).total_seconds())
    times = sorted(start + dt.timedelta(seconds=rng.randrange(span_s)) for _ in range(n_reports))
    sev_names, sev_w = list(SEVERITY_WEIGHTS), list(SEVERITY_WEIGHTS.values())

    for i, ((comp, code), ts) in enumerate(zip(picks, times), start=1):
        vessel = rng.choice(s.vessels)
        say_code = code in RARE_CODES or rng.random() < 0.7
        candidates = CODE_PARTS.get(code, [])
        parts = sorted(rng.sample(candidates, k=rng.randint(1, len(candidates)))) if candidates and rng.random() < 0.45 else []
        text = _transcript(rng, vessel, comp, code, say_code, parts)
        s.reports.append(FaultReport(i, vessel.vessel_code, vessel.vessel_class, vessel.engine_model,
                                     rng.choices(sev_names, weights=sev_w)[0], ts, text))
        s.truth.append(Truth(i, comp[0], code if say_code else "", tuple(parts)))
    return s


if __name__ == "__main__":
    g = generate()
    print(f"suppliers={len(g.suppliers)} vessels={len(g.vessels)} components={len(g.components)} parts={len(g.parts)} "
          f"substitutes={len(g.substitutes)} stock_rows={len(g.stock)} reports={len(g.reports)} digest={g.digest()[:16]}")
    for r in g.reports[:5]:
        print(f"  [{r.seq}] {r.vessel_code} {r.severity:8} {r.transcript}")
