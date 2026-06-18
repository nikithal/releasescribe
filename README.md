# ReleaseScribe

A stateful **LangGraph** agent that turns a range of merged commits/PRs into
polished, categorized **release notes** — and pauses for a human before it ever
writes anything.

Built for **The Gen Academy — Week 3: Build Your AI Agent** (Code track:
LangChain + LangGraph). Bring-your-own use case.

## One-liner

> My agent helps a **software maintainer** turn **a range of merged commits/PRs
> into polished, categorized release notes** in their **terminal**, replacing
> **the 1–2 hours of manually reading diffs and hand-writing a changelog each
> release**. It does **the fetching, grouping, summarizing, and drafting** on its
> own using **4 tools**, hands off to a human **before it creates the GitHub
> Release or writes CHANGELOG.md**, and I'll know it works when a maintainer can
> get **send-ready notes in under 3 minutes that they publish with no major edits
> 8 times out of 10**.

## Why it's a real agent (not a one-shot call)

- **Control flow** — a LangGraph state machine with conditional branches
  (empty range → clean stop; any tool error → route to human).
- **State** — typed `AgentState` checkpointed to SQLite; `thread_id = repo`, so
  re-runs remember the last released ref and only process newer commits.
- **Tool failure** — every network call has retry-with-backoff; hard failures
  surface as state, never crash the run.
- **Human-in-the-loop** — `interrupt_before=["publish"]`. The only *write* action
  is gated behind explicit approval; reads are autonomous.

## Architecture

```
fetch ──► (empty?) ──► end_empty
   │
   └─► enrich ──► categorize ──► draft ──► [⏸ human approves] ──► publish ──► record
                                                  │
   any node error ────────────────────────────────┴──► human_decision
```

Tools: `get_commits` (read), `get_pr_detail` (read), `categorize` (LLM/Nebius),
`draft_notes` (LLM/Nebius), `publish` (**write — gated**).

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # fill in GITHUB_TOKEN + NEBIUS_API_KEY

# dry-run (writes nothing):
python -m releasescribe.main run --repo psf/requests --from v2.31.0 --to v2.32.0

# write a local CHANGELOG.md after approval:
python -m releasescribe.main run --repo psf/requests --from v2.31.0 --to v2.32.0 --mode changelog

# inspect persisted memory:
python -m releasescribe.main show-last --repo psf/requests
```

## Framework (Week 3)

| Field | Answer |
|---|---|
| Agent goal | Turn a commit/PR range into categorized, publishable release notes. |
| Surface | CLI (Typer + Rich). |
| Steps | fetch → enrich → categorize → draft → **approve** → publish → record. |
| Tools | get_commits (R), get_pr_detail (R), categorize (LLM), draft_notes (LLM), publish (**W**). |
| Memory | SQLite checkpoint; last released ref per repo across sessions. |
| Never do | Publish/force-push without approval; touch repos without a supplied token. |
| HITL | Interrupt before `publish`; human approves / edits / rejects. |
| On failure | Retry 3× w/ backoff → else route to human; empty range → clean stop; bad JSON → re-ask once → fallback to uncategorized. |
| Success metric | Send-ready notes in <3 min, published with no major edits ≥8/10. |

## Nebius

Both LLM calls (`categorize`, `draft_notes`) hit **Nebius Token Factory** via its
OpenAI-compatible endpoint — satisfying the cohort requirement of ≥1 Nebius call.
