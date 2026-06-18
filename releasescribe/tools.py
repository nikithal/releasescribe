"""
tools.py — The agent's hands.

Read tools: get_commits, get_pr_detail   (safe, autonomous)
LLM tools : categorize, draft_notes      (Nebius Token Factory — required by handout)
Write tool: publish                      (GATED — only runs after human approval)

Every external call is wrapped in retry-with-backoff. On a hard failure we DON'T
crash the graph; we surface the error so the graph can route to the human. That
error-path discipline is exactly what the handout says separates a build from a demo.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Callable, TypeVar

import requests

from .state import CommitItem, CategorizedItem

T = TypeVar("T")

GITHUB_API = "https://api.github.com"
NEBIUS_BASE_URL = os.getenv("NEBIUS_BASE_URL", "https://api.studio.nebius.com/v1")
NEBIUS_MODEL = os.getenv("NEBIUS_MODEL", "meta-llama/Meta-Llama-3.1-70B-Instruct")


# --------------------------------------------------------------------------- #
# Generic retry wrapper — used by every network call.
# --------------------------------------------------------------------------- #
class ToolError(Exception):
    """Raised after retries are exhausted so the graph can route to a human."""


def with_retry(fn: Callable[[], T], *, attempts: int = 3, base_delay: float = 1.0,
               label: str = "call") -> T:
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — we intentionally catch broadly here
            last_exc = exc
            # Don't retry on clearly permanent client errors (auth/not-found).
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403, 404) and "rate limit" not in str(exc).lower():
                break
            sleep = base_delay * (2 ** i)
            time.sleep(sleep)
    raise ToolError(f"{label} failed after {attempts} attempts: {last_exc}")


def _gh_headers() -> dict:
    token = os.getenv("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# --------------------------------------------------------------------------- #
# READ tools
# --------------------------------------------------------------------------- #
def get_commits(repo: str, from_ref: str, to_ref: str) -> list[CommitItem]:
    """
    Use GitHub's compare endpoint to list commits in (from_ref, to_ref].
    Returns [] when there is nothing new — the caller treats that as a clean stop,
    not an error.
    """
    def _call() -> list[CommitItem]:
        url = f"{GITHUB_API}/repos/{repo}/compare/{from_ref}...{to_ref}"
        resp = requests.get(url, headers=_gh_headers(), timeout=20)
        resp.raise_for_status()
        data = resp.json()
        items: list[CommitItem] = []
        for c in data.get("commits", []):
            msg = c["commit"]["message"]
            items.append(CommitItem(
                sha=c["sha"][:10],
                message=msg.strip(),
                author=(c.get("author") or {}).get("login") or c["commit"]["author"]["name"],
                url=c["html_url"],
            ))
        return items

    return with_retry(_call, label=f"get_commits({repo})")


def get_pr_detail(repo: str, sha: str) -> dict:
    """Find the PR that introduced a commit and pull its title/body/labels."""
    def _call() -> dict:
        url = f"{GITHUB_API}/repos/{repo}/commits/{sha}/pulls"
        resp = requests.get(url, headers=_gh_headers(), timeout=20)
        resp.raise_for_status()
        prs = resp.json()
        if not prs:
            return {}
        pr = prs[0]
        return {
            "pr_number": pr["number"],
            "pr_title": pr["title"],
            "pr_body": (pr.get("body") or "")[:1500],
            "labels": [l["name"] for l in pr.get("labels", [])],
        }

    return with_retry(_call, label=f"get_pr_detail({sha})")


# --------------------------------------------------------------------------- #
# LLM tools (Nebius Token Factory, OpenAI-compatible API)
# --------------------------------------------------------------------------- #
def _nebius_chat(system: str, user: str, *, temperature: float = 0.2) -> str:
    def _call() -> str:
        key = os.getenv("NEBIUS_API_KEY")
        if not key:
            raise ToolError("NEBIUS_API_KEY is not set")
        resp = requests.post(
            f"{NEBIUS_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": NEBIUS_MODEL,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=180,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    return with_retry(_call, label="nebius_chat")


def _extract_json(text: str) -> dict:
    """Be forgiving: strip code fences / prose and grab the first JSON object."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object found")
    return json.loads(text[start:end + 1])


def categorize(items: list[CommitItem]) -> list[CategorizedItem]:
    """LLM call #1 — bucket + summarize each commit. Falls back gracefully."""
    from .prompts import CATEGORIZE_SYSTEM, CATEGORIZE_USER_TEMPLATE

    if not items:
        return []

    blocks = []
    for it in items:
        head = it.get("pr_title") or it["message"].splitlines()[0]
        body = it.get("pr_body") or ""
        labels = ", ".join(it.get("labels", []) or [])
        blocks.append(
            f"- sha: {it['sha']}\n  title: {head}\n  labels: {labels}\n  body: {body[:400]}"
        )
    user = CATEGORIZE_USER_TEMPLATE.format(commits_block="\n".join(blocks))

    # One re-ask on malformed JSON, then fall back to "uncategorized".
    for attempt in range(2):
        raw = _nebius_chat(CATEGORIZE_SYSTEM, user)
        try:
            parsed = _extract_json(raw)
            out: list[CategorizedItem] = []
            by_sha = {it["sha"]: it for it in items}
            for row in parsed.get("items", []):
                sha = str(row.get("sha", ""))[:10]
                out.append(CategorizedItem(
                    sha=sha,
                    category=row.get("category", "uncategorized"),
                    summary=row.get("summary", "").strip() or "(no summary)",
                    source_message=by_sha.get(sha, {}).get("message", ""),
                ))
            if out:
                return out
        except Exception:  # noqa: BLE001
            user += "\n\nYour last reply was not valid JSON. Return STRICT JSON only."

    # graceful fallback — never crash the run over a formatting hiccup
    return [
        CategorizedItem(sha=it["sha"], category="uncategorized",
                        summary=it["message"].splitlines()[0], source_message=it["message"])
        for it in items
    ]


def draft_notes(repo: str, from_ref: str, to_ref: str,
                categorized: list[CategorizedItem]) -> str:
    """LLM call #2 — assemble publishable Markdown."""
    from .prompts import DRAFT_SYSTEM, DRAFT_USER_TEMPLATE

    payload = json.dumps([dict(c) for c in categorized], indent=2)
    user = DRAFT_USER_TEMPLATE.format(
        repo=repo, from_ref=from_ref, to_ref=to_ref, categorized_json=payload
    )
    return _nebius_chat(DRAFT_SYSTEM, user, temperature=0.3).strip()


# --------------------------------------------------------------------------- #
# WRITE tool — the gated action. Only the graph (post-approval) calls this.
# --------------------------------------------------------------------------- #
def publish(repo: str, version: str, body_md: str, mode: str) -> str:
    """
    mode == "dry-run"   : write nothing, just echo (default, safest)
    mode == "changelog" : prepend to a local CHANGELOG.md
    mode == "release"   : create a GitHub Release (requires GITHUB_TOKEN w/ repo scope)
    """
    if mode == "dry-run":
        return "[dry-run] nothing published."

    if mode == "changelog":
        header = f"# {version}\n\n{body_md}\n\n"
        existing = ""
        if os.path.exists("CHANGELOG.md"):
            with open("CHANGELOG.md", encoding="utf-8") as fh:
                existing = fh.read()
        with open("CHANGELOG.md", "w", encoding="utf-8") as fh:
            fh.write(header + existing)
        return "CHANGELOG.md updated."

    if mode == "release":
        def _call() -> str:
            url = f"{GITHUB_API}/repos/{repo}/releases"
            resp = requests.post(
                url, headers=_gh_headers(),
                json={"tag_name": version, "name": version, "body": body_md},
                timeout=20,
            )
            resp.raise_for_status()
            return f"GitHub Release created: {resp.json().get('html_url')}"

        return with_retry(_call, label="publish_release")

    raise ToolError(f"unknown publish mode: {mode}")
