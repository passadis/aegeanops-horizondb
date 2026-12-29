# ADR 0009: Search reranks with the managed reranker, falls back to the fused order on a 429, and agents don't rerank

- **Status:** Proposed (2026-12-28)
- **Changes the brief:** no. BRIEF section 4 planned `ai.rank()` on the search candidates; this builds it and records
  two choices the brief didn't foresee: what happens when the model is throttled, and who gets to use it.

## Decision

1. **Where.** Reranking is an optional last stage of the existing typed function `ops.search_faults`
   (`p_rerank`, `p_rerank_pool`; migrations 0018 and 0020). BM25, DiskANN and exact-code candidates are fused with
   RRF as before. The fused top 30 then go to `ai.rank(..., model => 'default-reranker')`, the managed
   Cohere-rerank-v4.0-fast. Learn recommends reranking 20–50 candidates
   ([semantic-rank-function](https://learn.microsoft.com/azure/horizondb/ai/semantic-rank-function)).
   Each hit keeps `fused_rank`, so a reader can see what the cross-encoder changed. `p_rerank` defaults to false,
   so every existing caller gets the same ranking as before.
2. **Throttled means fused, not failed.** When the model call raises SQLSTATE 58000 (how the 429 surfaces), the
   function returns the fused order with `rerank_status = 'unavailable: <model error>'`. The UI shows a banner saying
   so. Any other error still raises.
3. **Who reranks.** The human's Search tab, with reranking on by default (`GET /faults/search?rerank=true`). Agent A's
   `search_faults` tool keeps the fused order.
4. **Not `ai.search(rerank => true)`.** It filters only after retrieval (CHALLENGE, milestone 3), and our filters must
   apply inside each ranker.

## Why

- **The limit is real and undocumented.** On 2026-12-28 the managed reranker allowed 4 calls in 96 s. After about one
  call it answered `429 ... RateLimitReached ... Retry after 6–30 seconds` (BLOG_NOTES). The AI Model Management page
  states no limit for the managed models.
- **Fallback.** Without it, one throttled call would turn a working hybrid search into an error. The fused order is
  still a good answer: precision@10 was 0.953 in milestone 3.
- **Agents.** A triage makes several `search_faults` calls in seconds. With reranking on, the agents would spend
  the reranker's quota and leave the person at the Search tab throttled. Agent A also re-reads the candidates
  itself, with a model. So the reranker goes where it is visible: to the human.

## Alternatives considered

- **Rerank everywhere, retry on 429 inside SQL.** A `pg_sleep` retry loop would hold a database connection and a
  search request for up to 30 s. Rejected.
- **Bring our own reranker deployment with more quota.** That needs a Foundry deployment registered with
  `model_registry.model_add`. The AI Model Management page's BYOM example uses `subscription-key`, which
  non-negotiable 2 forbids. Whether a keyless BYOM route exists is UNVERIFIED. Not pursued, because it would also be
  a new billable resource.
- **Leave the reranker unused.** That was the state before this ADR. The user asked for every managed model to be
  shown at the step it powers, and for planned features to be built rather than documented as missing.

## Consequences

- A search result now says how it was ranked: `rerank_status` is `off`, `reranked` or `unavailable: ...`.
- The rerank benchmark (`bench/search_bench.py --parts rerank`) is paced at 20 s per query, so it takes about
  15 minutes.
- Tests accept either outcome and check its invariants. One test waits up to about 2.5 minutes for a real reranked
  answer.
- Re-running migrations in full exposed that a DROP + CREATE migration must also drop its own signature. 0018 now does
  (BLOG_NOTES).
