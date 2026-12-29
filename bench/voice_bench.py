"""Voice benchmark (milestone 5): do part numbers and alarm codes survive engine-room noise through MAI-Transcribe-2.5,
with and without the phrase list from ops.phrase_list()?

Fixed seed. 20 seed reports that quote both an error code and part numbers (eval.fault_truth) are spoken by
MAI-Voice-2.1-Flash (en-GB-Harry, 16 kHz PCM), cached locally (bench/.cache/voice/, gitignored) so a re-run doesn't
pay twice. Seeded synthetic engine-room noise is mixed in: brown noise plus a 25 Hz firing-frequency hum with
harmonics and a gearbox whine. Each clip is transcribed clean and at 20, 10 and 5 dB SNR, each with and without
the phrase list: 160 transcriptions, about 0.5 audio hours.

Metrics per transcription:
- codes_exact: how many of the expected codes (error code + part numbers) appear verbatim, hyphen included.
- WER: word error rate against the spoken text, after lowercasing and removing punctuation and hyphens.
- Client latency of the call.

Limitation: synthetic speech plus synthetic noise is not a real engine room (no reverberation, no shouting,
one voice).

  python bench/voice_bench.py --host ... --user ... --endpoint https://<account>.cognitiveservices.azure.com
  python bench/voice_bench.py --host ... --user ... --rescore bench/results/voice-<date>.csv
      # no Speech calls: applies the API's code normalisation (speech.normalize_codes) to the stored transcripts
      # and writes voice-<date>-normalized.csv next to the raw file, which is left unchanged
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import pathlib
import random
import re
import statistics
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave
from xml.sax.saxutils import escape

from azure.identity import AzureCliCredential

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "db"))
import migrate  # noqa: E402

SEED = 20261229
N = 20
SNRS = [None, 20, 10, 5]                  # None = clean
VOICE = "en-GB-Harry:MAI-Voice-2.1-Flash"
STT = "MAI-Transcribe-2.5"
RATE = 16000
CACHE = HERE / ".cache" / "voice"
RESULTS = HERE / "results"


def post(url, body, headers, token, tries=4):
    for i in range(tries):
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={**headers, "Authorization": f"Bearer {token}", "User-Agent": "aegeanops-bench"})
        try:
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read(), (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < tries - 1:
                time.sleep(10 * (i + 1))
                continue
            raise SystemExit(f"{url.split('?')[0]} -> HTTP {e.code}: {e.read()[:300]!r}")


def speak(base, token, fid, text):
    path = CACHE / f"{fid}.wav"
    if not path.exists():
        ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
                f'<voice name="{VOICE}">{escape(text)}</voice></speak>')
        audio, _ = post(f"{base}/tts/cognitiveservices/v1", ssml.encode(),
                        {"Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": "riff-16khz-16bit-mono-pcm"}, token)
        path.write_bytes(audio)
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2
        return list(struct.unpack(f"<{w.getnframes()}h", w.readframes(w.getnframes())))


def engine_noise(n, rng):
    """Brown noise + 25 Hz hum with harmonics + a 1.1 kHz gearbox whine, unit RMS."""
    out, b = [], 0.0
    phase = [rng.random() * 2 * math.pi for _ in range(6)]
    for i in range(n):
        b = 0.995 * b + rng.gauss(0, 1) * 0.1
        t = i / RATE
        hum = sum(math.sin(2 * math.pi * 25 * k * t + phase[k]) / k for k in range(1, 5))
        whine = 0.3 * math.sin(2 * math.pi * 1100 * t + phase[5])
        out.append(b + 0.6 * hum + whine + 0.15 * rng.gauss(0, 1))
    rms = math.sqrt(sum(x * x for x in out) / n)
    return [x / rms for x in out]


def mix(speech, noise, snr):
    if snr is None:
        return speech
    rms_s = math.sqrt(sum(x * x for x in speech) / len(speech))
    k = rms_s / (10 ** (snr / 20))
    mixed = [s + k * v for s, v in zip(speech, noise)]
    peak = max(1.0, max(abs(x) for x in mixed) / 32767)
    return [int(x / peak) for x in mixed]


def to_wav(samples):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def transcribe(base, token, wav, phrases):
    definition = {"enhancedMode": {"enabled": True, "model": STT, "modelOptions": {"transcribeStyle": "clean"}},
                  "locales": ["en"]}
    if phrases:
        definition["phraseList"] = {"phrases": phrases}
    bd = uuid.uuid4().hex
    body = b"".join([f'--{bd}\r\nContent-Disposition: form-data; name="audio"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode(),
                     wav, b"\r\n", f'--{bd}\r\nContent-Disposition: form-data; name="definition"\r\n\r\n'.encode(),
                     json.dumps(definition).encode(), f"\r\n--{bd}--\r\n".encode()])
    raw, ms = post(f"{base}/speechtotext/transcriptions:transcribe?api-version=2025-10-15", body,
                   {"Content-Type": f"multipart/form-data; boundary={bd}"}, token)
    d = json.loads(raw)
    return " ".join(p.get("text", "") for p in d.get("combinedPhrases") or []), ms


def words(s):
    return re.sub(r"[^a-z0-9 ]", " ", s.lower().replace("-", "")).split()


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
    return d[len(h)] / max(1, len(r))


def rescore(args) -> int:
    sys.path.insert(0, str(HERE.parent / "app" / "api"))
    from aegeanops_api.speech import normalize_codes
    c = migrate.connect(args.host, args.user)
    phrases = [r[0] for r in c.execute("SELECT phrase FROM ops.phrase_list()").fetchall()]
    truth = {r[0]: [r[1], *r[2]] for r in c.execute("SELECT fault_id, error_code, part_numbers FROM eval.fault_truth")}
    src = pathlib.Path(args.rescore)
    rows = list(csv.DictReader(src.open(encoding="utf-8")))
    agg = {}
    for r in rows:
        text, _ = normalize_codes(r["transcript"], phrases)
        codes = truth[int(r["fault_id"])]
        r["codes_exact_normalized"] = sum(1 for x in codes if x.upper() in text.upper())
        k = agg.setdefault((r["snr_db"], r["phrase_list"]), [0, 0, 0])
        k[0] += int(r["codes_expected"]); k[1] += int(r["codes_exact"]); k[2] += r["codes_exact_normalized"]
    out = src.with_name(src.stem + "-normalized.csv")
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    print("snr   phrase_list  codes exact raw    after normalize_codes")
    for (snr, pl), (e, raw, norm) in agg.items():
        print(f"{snr:5} {pl:12} {raw:3}/{e} ({raw / e:.3f})    {norm:3}/{e} ({norm / e:.3f})")
    print(f"written: {out}")
    return 0


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--host", required=True)
    a.add_argument("--user", required=True)
    a.add_argument("--endpoint", help="https://<account>.cognitiveservices.azure.com")
    a.add_argument("--rescore", help="an existing raw CSV: add the normalised code score, no Speech calls")
    args = a.parse_args()
    if args.rescore:
        return rescore(args)
    CACHE.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(exist_ok=True)
    c = migrate.connect(args.host, args.user)
    rows = c.execute("""SELECT r.id, r.transcript, t.error_code, t.part_numbers FROM eval.fault_truth t
                          JOIN ops.fault_reports r ON r.id = t.fault_id
                         WHERE t.error_code <> '' AND cardinality(t.part_numbers) > 0 ORDER BY r.id""").fetchall()
    rng = random.Random(SEED)
    picks = rng.sample(rows, N)
    phrases = [r[0] for r in c.execute("SELECT phrase FROM ops.phrase_list()").fetchall()]
    base = args.endpoint.rstrip("/")
    cred = AzureCliCredential()
    token = cred.get_token("https://cognitiveservices.azure.com/.default").token
    meta = {"date": dt.date.today().isoformat(), "seed": SEED, "stt": STT, "voice": VOICE,
            "region": "swedencentral", "api_version": "2025-10-15", "phrases": len(phrases)}
    path = RESULTS / f"voice-{meta['date']}.csv"
    cols = [*meta, "fault_id", "snr_db", "phrase_list", "audio_s", "codes_expected", "codes_exact", "wer",
            "transcribe_ms", "transcript"]
    agg = {}
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for fid, text, err, parts in picks:
            speech = speak(base, token, fid, text)
            noise = engine_noise(len(speech), random.Random(SEED + fid))
            codes = [err, *parts]
            for snr in SNRS:
                wav = to_wav(mix(speech, noise, snr))
                for pl in (False, True):
                    hyp, ms = transcribe(base, token, wav, phrases if pl else [])
                    exact = sum(1 for x in codes if x.upper() in hyp.upper())
                    e = wer(text, hyp)
                    w.writerow({**meta, "fault_id": fid, "snr_db": "clean" if snr is None else snr, "phrase_list": pl,
                                "audio_s": round(len(speech) / RATE, 2), "codes_expected": len(codes), "codes_exact": exact,
                                "wer": round(e, 4), "transcribe_ms": round(ms), "transcript": hyp})
                    k = agg.setdefault(("clean" if snr is None else snr, pl), {"exp": 0, "ok": 0, "wer": [], "ms": []})
                    k["exp"] += len(codes); k["ok"] += exact; k["wer"].append(e); k["ms"].append(ms)
            print(f"report {fid}: done", flush=True)
    print(f"meta: {meta}")
    print("snr   phrase_list  codes exact      mean WER  median ms")
    for (snr, pl), k in agg.items():
        print(f"{snr!s:5} {pl!s:12} {k['ok']:3}/{k['exp']:3} ({k['ok'] / k['exp']:.3f})  {statistics.mean(k['wer']):.3f}     "
              f"{statistics.median(k['ms']):.0f}")
    print(f"raw: {path.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
