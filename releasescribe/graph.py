"""
graph.py — The LangGraph state machine. This is the control flow.

Flow:
    fetch ──► (empty?) ──► end_empty
       │
       └─► enrich ──► categorize ──► draft ──► [INTERRUPT: human approves] ──► publish ──► record
                                                          │
    any node error ──────────────────────────────────────┴──► human_decision

Memory across sessions: we compile with SqliteSaver and run with thread_id=repo,
so re-runs resume and remember `last_released_ref`.
HITL: interrupt_before=["publish"] pauses the graph and surfaces the draft.
"""
from __future__ import annotations

import sqlite3

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.sqlite import SqliteSaver

from .state import AgentState
from . import tools


# --------------------------------------------------------------------------- #
# Nodes
# --------------------------------------------------------------------------- #
def fetch_node(state: AgentState) -> dict:
    try:
        commits = tools.get_commits(state["repo"], state["from_ref"], state["to_ref"])
        return {"raw_commits": commits, "error": None}
    except tools.ToolError as exc:
        return {"error": f"fetch failed: {exc}", "raw_commits": []}


def enrich_node(state: AgentState) -> dict:
    """Attach PR title/body/labels per commit. A single PR failure is non-fatal."""
    enriched = []
    for c in state.get("raw_commits", []):
        try:
            detail = tools.get_pr_detail(state["repo"], c["sha"])
            enriched.append({**c, **detail})
        except tools.ToolError:
            enriched.append(c)  # degrade gracefully — keep the bare commit
    return {"enriched": enriched, "error": None}


def categorize_node(state: AgentState) -> dict:
    try:
        cats = tools.categorize(state.get("enriched", []))
        return {"categorized": cats, "error": None}
    except tools.ToolError as exc:
        return {"error": f"categorize failed: {exc}"}


def draft_node(state: AgentState) -> dict:
    try:
        md = tools.draft_notes(
            state["repo"], state["from_ref"], state["to_ref"],
            state.get("categorized", []),
        )
        return {"draft_md": md, "error": None}
    except tools.ToolError as exc:
        return {"error": f"draft failed: {exc}"}


def publish_node(state: AgentState) -> dict:
    """
    Runs ONLY after the human-in-the-loop interrupt has been resumed with
    approved=True. If the human declined, we skip writing.
    """
    if not state.get("approved"):
        return {"error": "not approved — nothing published."}
    body = state.get("human_edits") or state.get("draft_md", "")
    try:
        result = tools.publish(
            state["repo"], state["to_ref"], body, state.get("publish_mode", "dry-run"),
        )
        return {"error": None, "draft_md": body, "_publish_result": result}  # type: ignore
    except tools.ToolError as exc:
        return {"error": f"publish failed: {exc}"}


def record_node(state: AgentState) -> dict:
    """Persist the new released ref so the next run only sees newer commits."""
    return {"last_released_ref": state["to_ref"]}


def end_empty_node(state: AgentState) -> dict:
    return {"error": None, "draft_md": "No new commits in range — nothing to release."}


def human_decision_node(state: AgentState) -> dict:
    """Terminal node we route to when something broke. main.py reads state['error']."""
    return {}


# --------------------------------------------------------------------------- #
# Conditional edges
# --------------------------------------------------------------------------- #
def after_fetch(state: AgentState) -> str:
    if state.get("error"):
        return "human_decision"
    if not state.get("raw_commits"):
        return "end_empty"
    return "enrich"


def error_gate(next_node: str):
    """Generic guard: if a node set an error, divert to the human; else continue."""
    def _router(state: AgentState) -> str:
        return "human_decision" if state.get("error") else next_node
    return _router


# --------------------------------------------------------------------------- #
# Build + compile
# --------------------------------------------------------------------------- #
def build_graph(checkpoint_path: str = "checkpoints.db"):
    g = StateGraph(AgentState)

    g.add_node("fetch", fetch_node)
    g.add_node("enrich", enrich_node)
    g.add_node("categorize", categorize_node)
    g.add_node("draft", draft_node)
    g.add_node("publish", publish_node)
    g.add_node("record", record_node)
    g.add_node("end_empty", end_empty_node)
    g.add_node("human_decision", human_decision_node)

    g.set_entry_point("fetch")
    g.add_conditional_edges("fetch", after_fetch,
                            {"enrich": "enrich", "end_empty": "end_empty",
                             "human_decision": "human_decision"})
    g.add_conditional_edges("enrich", error_gate("categorize"),
                            {"categorize": "categorize", "human_decision": "human_decision"})
    g.add_conditional_edges("categorize", error_gate("draft"),
                            {"draft": "draft", "human_decision": "human_decision"})
    g.add_conditional_edges("draft", error_gate("publish"),
                            {"publish": "publish", "human_decision": "human_decision"})
    g.add_conditional_edges("publish", error_gate("record"),
                            {"record": "record", "human_decision": "human_decision"})
    g.add_edge("record", END)
    g.add_edge("end_empty", END)
    g.add_edge("human_decision", END)

    conn = sqlite3.connect(checkpoint_path, check_same_thread=False)
    checkpointer = SqliteSaver(conn)

    # interrupt_before=["publish"] is the human-in-the-loop gate: the graph pauses
    # right before the only write action and waits for us to approve/edit/reject.
    return g.compile(checkpointer=checkpointer, interrupt_before=["publish"])
