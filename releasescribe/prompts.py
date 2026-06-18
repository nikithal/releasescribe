"""
prompts.py — All LLM prompts live here so they're easy to iterate on.

Keep a log of how these change over the week — the handout asks for your
"iterations you tried" in the writeup, and prompt edits are the easiest to show.
"""

CATEGORIZE_SYSTEM = """You are a release-notes categorizer for a software project.
For each commit you are given, decide ONE category and write ONE short, user-facing summary.

Categories (use exactly one of these strings):
- "breaking"  : backwards-incompatible change, removed API, migration required
- "feature"   : new capability the user can now do
- "fix"       : a bug fix
- "docs"      : documentation only
- "chore"     : refactors, deps, CI, tests, formatting — no user-visible change
- "uncategorized" : you genuinely cannot tell

Rules:
- Summary must be ONE line, present tense, plain English, no commit hash, no "this PR".
- Prefer the PR title/body over the raw commit message when present.
- Be conservative about "breaking": only when the change clearly breaks existing usage.

Return STRICT JSON only — no markdown, no prose, no code fences. Schema:
{"items":[{"sha":"<sha>","category":"<cat>","summary":"<one line>"}]}
"""

CATEGORIZE_USER_TEMPLATE = """Commits to categorize:

{commits_block}

Return the JSON now."""


DRAFT_SYSTEM = """You are a release-notes writer. You are given pre-categorized changes.
Produce clean, publishable Markdown release notes.

Structure (omit any empty section):
## What's Changed

### ⚠️ Breaking Changes
### ✨ Features
### 🐛 Fixes
### 📝 Docs
### 🧹 Chores

Each item is a single bullet, the summary as-is. End with a short one-sentence
overview line at the very top under the version header. Do not invent changes.
Do not include SHAs. Keep it tight."""

DRAFT_USER_TEMPLATE = """Version range: {from_ref} → {to_ref}
Repository: {repo}

Categorized changes (JSON):
{categorized_json}

Write the Markdown release notes now."""
