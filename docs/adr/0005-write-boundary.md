# ADR 0005: Write boundary: agents propose, the API commits after a human click

- **Status:** Accepted (2026-12-28, by the project owner)
- **Changes the brief:** yes. In BRIEF.md agent B is the only database writer and reserves parts itself.
- **Context:** `docs/CHALLENGE.md` E4 and top-10 item 2.

## Context

The brief requires a human click before a part is reserved or a work order opened. Its design still gave agent B, an LLM-driven hosted agent, the database grants that do the reservation. A prompt, a transcript or a retrieved document can steer an LLM-driven identity into using any grant it holds. So "a human must approve" was a convention, not a control.

## Decision

1. **Agents propose.** Agent B's database role has `EXECUTE` on exactly one write function, `propose_repair(...)`. It inserts a row into `repair_proposals` with status `pending`. The role has no table grants, and no grant on stock, reservations or work orders.
2. **The API commits.** `approve_and_reserve(proposal_id uuid, approval_id uuid)` is a `SECURITY DEFINER` function owned by a non-login owner role, with `search_path` pinned. Only the API's role, mapped to its managed identity, has `EXECUTE` on it. In one transaction, it:
   - checks that an `approvals` row exists for the proposal, written by the API from an authenticated human session, and not already used;
   - refuses if the approver's identity equals the proposing identity (no self-approval);
   - conditionally decrements stock (`UPDATE ... WHERE on_hand >= qty`) and fails if stock is insufficient;
   - inserts the reservation, the work order and an audit row.
3. **Typed calls only.** The API validates input with Pydantic before calling the function. No model ever produces SQL text.
4. **Tests prove the boundary** in milestone 3:
   - agent B's role can't `INSERT`/`UPDATE` stock, reservations or work orders, and can't `EXECUTE approve_and_reserve`;
   - self-approval is refused;
   - a replayed approval is refused.

## Consequences

- The human click is a database-enforced precondition: a prompt-injected agent can at worst create a pending proposal.
- Spike 4 gets simpler: agent B's only write is one function call. Spike 4's probe agent checks that it can call `propose_repair` and can't do anything else.
- The API becomes a required component on the write path. That matches the brief's architecture, which already has a FastAPI service.
- Agent B is less autonomous than the brief's story implies. The blog says so and explains why.
