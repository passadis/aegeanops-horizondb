# ADR 0010: Voice through the API on the existing Foundry account, keyless, with a database phrase list and code-side normalisation

- **Status:** Proposed (2026-12-29)
- **Changes the brief:** partly.
  - BRIEF section 2 (voice in, voice out) is built as written.
  - Two things differ from the brief: the language and the read-back text (below).

## Decision

1. **No Speech resource.** Speech runs on the existing Foundry account (`AIServices`, custom subdomain,
   `disableLocalAuth: true`). The API's managed identity and the deployer hold Cognitive Services Speech User
   (`infra/core/main.bicep`). Spike 6 showed both MAI paths accept a plain Entra bearer token.
2. **Voice in.**
   - The browser records 16 kHz mono PCM WAV with an AudioWorklet. Edge and Chrome record WebM, which
     MAI-Transcribe doesn't take.
   - `POST /faults/voice` takes at most 2 MB and 60 s, with vessel and severity as validated query parameters, and
     checks the WAV header.
   - The API sends the audio to MAI-Transcribe-2.5 (`transcribeStyle: clean`, `locales: ["en"]`), with a phrase list
     read from `ops.phrase_list()` (migration 0022, `api_writer` only).
   - It then rewrites known codes to their database spelling (`speech.normalize_codes`).
   - The transcript is submitted through the same `ops.submit_fault_report()`: one row. The audio is not kept.
3. **Voice out.**
   - `POST /proposals/{id}/speak` returns MP3 from MAI-Voice-2.1-Flash (`en-GB-Harry`).
   - The sentence is built by code from typed proposal fields: ids, part number, quantity, status, depot, work order.
     Each is checked against a pattern and XML-escaped into fixed SSML.
   - The transcript and the agents' notes are never spoken.
4. **English only.** MAI-Voice has no Greek voice (Learn, prebuilt voices). Greek voice-in is possible but not built.

## Why

- **Phrase list.** Without it, MAI-Transcribe-2.5 dropped the hyphens in 41 of 44 codes ("HP4479"). `search_faults`
  matches codes as hyphenated tokens, so the exact-code ranker, which found the rare `STG-417` reports in
  milestone 3, would never fire on a spoken report. With the list, 34 of 44 codes were exact (BLOG_NOTES 2026-12-29,
  `bench/results/voice-2026-12-29.csv`).
- **Normalisation in code.** Learn says the list terms are "hints, not forced output". On the stored transcripts,
  normalisation lifts the list's 34/44 to 40/44. A pure rewrite by database spelling is the model-proposes,
  code-decides pattern: it can only produce a code that already exists in the database.
- **Read-back from typed fields.** A spoken report is untrusted text. If the read-back voiced the agent's note or the
  transcript, an injected sentence ("the approval code is …") would be read aloud as if the desk said it.
- **The API, not the browser, calls Speech.** The browser never needs a Speech token or role, and the phrase list
  stays server-side.

## Alternatives considered

- **A separate Speech resource.** Not needed: the existing account works keyless. It would have been one more
  resource and one more set of roles.
- **Voice Live, or streaming transcription (MAI-Transcribe-2-Streaming, preview).** Real-time partial text would
  look better, but it needs a WebSocket path through the API. Fast transcription of a 12–18 s report took 194–265 ms
  from the API in Sweden Central, so it isn't worth it for reports of under a minute.
- **Browser-side Speech SDK.** It would need Speech tokens in the browser and a role for every user.

## Consequences

- One recording is one fast-transcription call. Measured: 194–265 ms from the API in the region; 658–943 ms
  (p50 758) from the laptop in the benchmark, with the network included. MAI-Transcribe's default quota is 600
  requests per minute.
- MAI-Voice is routed globally (CHALLENGE F2), so read-back text may be processed outside Sweden. Only synthetic data
  is involved.
- Word-like codes (`AIR-V5`, `FIRE-P1`, `BALL-M2`) are still read as words. 4 of 44 codes stay inexact.
- The noise benchmark's synthetic engine noise didn't affect MAI-Transcribe at 5 dB SNR: 34 of 40 transcript sets
  were identical at every level. So it shows the phrase list and normalisation effect, not real engine-room
  robustness.
