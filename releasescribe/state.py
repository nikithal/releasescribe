"""
state.py — The explicit agent state.

State is the graded "hard part" of an agentic system. We keep it ONE place,
fully typed, so nothing is hand-waved. This same dict is checkpointed to SQLite
(via LangGraph's checkpointer), which is what gives us memory across sessions:
on the next run for the same repo we know the last released ref.
"""
from __future__ import annotations

from typing import TypedDict, Optional
from typing_extensions import NotRequired


class CommitItem(TypedDict):
    """One raw commit pulled from GitHub."""
    sha: str
    message: str
    author: str
    url: str
    pr_number: NotRequired[Optional[int]]
    pr_title: NotRequired[Optional[str]]
    pr_body: NotRequired[Optional[str]]
    labels: NotRequired[list[str]]


class CategorizedItem(TypedDict):
    """A commit after the LLM has bucketed and summarized it."""
    sha: str
    category: str          # one of: feature | fix | breaking | chore | docs | uncategorized
    summary: str           # one-line human-readable summary
    source_message: str


class AgentState(TypedDict):
    """
    The single source of truth that flows through every node in the graph.

    Read fields are populated by tool nodes; write happens only after approval.
    """
    # --- inputs ---
    repo: str                       # "owner/name"
    from_ref: str                   # tag/sha to start from (exclusive)
    to_ref: str                     # tag/sha to end at (inclusive), e.g. "HEAD"
    publish_mode: str               # "changelog" | "release" | "dry-run"

    # --- working memory (filled step by step) ---
    raw_commits: NotRequired[list[CommitItem]]
    enriched: NotRequired[list[CommitItem]]
    categorized: NotRequired[list[CategorizedItem]]
    draft_md: NotRequired[str]

    # --- control + human-in-the-loop ---
    approved: NotRequired[bool]
    human_edits: NotRequired[Optional[str]]   # if the human hand-edits the draft

    # --- error path ---
    error: NotRequired[Optional[str]]
    retries: NotRequired[int]

    # --- persisted memory across sessions ---
    last_released_ref: NotRequired[Optional[str]]
