"""Azure Speech with the API's managed identity (milestone 5, spike 6). No keys: the Foundry account has
disableLocalAuth and the identity holds Cognitive Services Speech User only.

- transcribe(): fast transcription, MAI-Transcribe-2.5 (enhancedMode), with a phrase list from the database.
- proposal_sentence() + synthesize(): read a proposal back with MAI-Voice-2.1-Flash. The sentence is built here from
  typed fields only, each checked against a strict pattern, and XML-escaped into a fixed SSML template. No transcript,
  model note or retrieved text is ever spoken (non-negotiable 5).
"""
from __future__ import annotations

import json
import os
import re
import struct
import time
import urllib.error
import urllib.request
import uuid
from xml.sax.saxutils import escape

from . import db

SCOPE = "https://cognitiveservices.azure.com/.default"
STT_MODEL = "MAI-Transcribe-2.5"
VOICE = "en-GB-Harry:MAI-Voice-2.1-Flash"
MAX_WAV_BYTES = 2_000_000           # 16 kHz, 16-bit mono: ~62 s
MAX_SECONDS = 60
CODE = re.compile(r"^[A-Z0-9]+(?:-[A-Z0-9]+)*$")
DEPOT = re.compile(r"^[A-Za-z ]{2,40}$")
STATUS = {"pending", "approved", "rejected", "failed"}


class SpeechError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _endpoint() -> str:
    return os.environ["AEGEANOPS_SPEECH_ENDPOINT"].rstrip("/")


def _token() -> str:
    return db._credential().get_token(SCOPE).token


def wav_seconds(wav: bytes) -> float:
    """Validate a PCM WAV header and return its duration. Raises ValueError for anything else."""
    if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    pos, fmt = 12, None
    while pos + 8 <= len(wav):
        cid, size = wav[pos:pos + 4], struct.unpack("<I", wav[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            fmt = struct.unpack("<HHIIHH", wav[pos + 8:pos + 24])
        elif cid == b"data":
            if fmt is None:
                raise ValueError("WAV data before fmt")
            audio_format, channels, rate, byte_rate, _, bits = fmt
            if audio_format != 1 or channels != 1 or bits != 16 or not 8000 <= rate <= 48000:
                raise ValueError("expected 16-bit mono PCM, 8-48 kHz")
            return min(size, len(wav) - pos - 8) / byte_rate
        pos += 8 + size + (size & 1)
    raise ValueError("WAV has no data chunk")


def _post(url: str, body: bytes, headers: dict, timeout: int = 60) -> tuple[bytes, float]:
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={**headers, "Authorization": f"Bearer {_token()}", "User-Agent": "aegeanops-api"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as e:
        raise SpeechError(502, f"speech service returned {e.code}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise SpeechError(502, f"speech service unreachable ({type(e).__name__})") from None


def transcribe(wav: bytes, phrases: list[str]) -> dict:
    """MAI-Transcribe-2.5 on one WAV. Returns text, audio length and the measured call time."""
    definition = {"enhancedMode": {"enabled": True, "model": STT_MODEL, "modelOptions": {"transcribeStyle": "clean"}},
                  "locales": ["en"]}
    if phrases:
        definition["phraseList"] = {"phrases": phrases}
    boundary = uuid.uuid4().hex
    body = b"".join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="report.wav"\r\n'
        f"Content-Type: audio/wav\r\n\r\n".encode(), wav, b"\r\n",
        f'--{boundary}\r\nContent-Disposition: form-data; name="definition"\r\n\r\n'.encode(),
        json.dumps(definition).encode(), f"\r\n--{boundary}--\r\n".encode()])
    raw, ms = _post(f"{_endpoint()}/speechtotext/transcriptions:transcribe?api-version=2025-10-15", body,
                    {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    out = json.loads(raw)
    text = " ".join(p.get("text", "") for p in out.get("combinedPhrases") or []).strip()
    return {"text": text, "audio_ms": out.get("durationMilliseconds"), "transcribe_ms": round(ms), "model": STT_MODEL}


def normalize_codes(text: str, phrases: list[str]) -> tuple[str, list[str]]:
    """Code decides, after the model: rewrite any spelling of a known code that differs only by hyphens or spaces
    ("AC7040", "AC 7040", "STP-OC-1") to the canonical code from the database ("AC-7040", "STP-OC1"). Only phrase-list
    entries shaped like a code and containing a digit are used, so ordinary words are never rewritten. Returns the
    text and the codes it rewrote."""
    changed = []
    codes = sorted({p for p in phrases if CODE.match(p) and "-" in p and any(ch.isdigit() for ch in p)}, key=len, reverse=True)
    for code in codes:
        chars = code.replace("-", "")
        pat = re.compile(r"(?<![A-Za-z0-9-])" + r"[\s-]?".join(map(re.escape, chars)) + r"(?![A-Za-z0-9-])", re.I)
        new, n = pat.subn(code, text)
        if n and new != text:
            changed.append(code)
        text = new
    return text, changed


def spell(code: str) -> str:
    """HP-4479 -> 'H P, 4 4 7 9': read character by character, as a technician would."""
    if not CODE.match(code):
        raise ValueError("not a code")
    return ", ".join(" ".join(group) for group in code.split("-"))


def proposal_sentence(p: dict) -> str:
    """The read-back text, from typed fields only. Raises ValueError if any field isn't the shape it must be."""
    pid, fid, qty, status = int(p["id"]), int(p["fault_id"]), int(p["qty"]), p["status"]
    if status not in STATUS or not 1 <= qty <= 99:
        raise ValueError("unexpected proposal fields")
    part = spell(p["part_no"])
    vessel = f" on vessel {spell(p['vessel_code'])}" if p.get("vessel_code") else ""
    head = f"Proposal {pid}, for report {fid}{vessel}: {qty} of part {part}."
    if status == "pending":
        return f"{head} It is waiting for your approval. Nothing has been reserved."
    if status == "rejected":
        return f"{head} It was rejected. Nothing was reserved."
    if status == "failed":
        return f"{head} It could not be reserved. Nothing was reserved."
    depot = p.get("depot") or ""
    if not DEPOT.match(depot) or p.get("work_order_id") is None:
        raise ValueError("approved proposal without depot or work order")
    return f"{head} It is approved and reserved at {depot}. Work order {int(p['work_order_id'])} is open."


def ssml(sentence: str) -> str:
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
            f'<voice name="{VOICE}">{escape(sentence)}</voice></speak>')


def synthesize(sentence: str) -> tuple[bytes, float]:
    return _post(f"{_endpoint()}/tts/cognitiveservices/v1", ssml(sentence).encode(),
                 {"Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3"})
