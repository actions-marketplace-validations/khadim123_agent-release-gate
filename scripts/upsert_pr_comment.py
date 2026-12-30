#!/usr/bin/env python3
"""Create or update the single Agent Release Gate comment on a pull request.

Uses only the standard library. The comment is located by its hidden marker
(<!-- agent-release-gate -->) so re-runs update the same comment instead of
posting duplicates. Requires a token with pull-requests: write on the PR repo.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MARKER = "<!-- agent-release-gate -->"
MAX_BODY = 60_000  # GitHub's hard limit is 65,536 characters.
USER_AGENT = "agent-release-gate/0.1.0"


def build_body(summary: str, report: dict[str, Any] | None = None) -> str:
    text = summary.strip()
    if MARKER not in text:
        raise ValueError(f"summary does not contain the marker {MARKER!r}")
    run = (report or {}).get("run") or {}
    if run.get("id"):
        footer = (
            f"\n\n<sub>Run `{run['id']}` · "
            f"[JSON report](https://github.com/{os.environ.get('GITHUB_REPOSITORY', 'OWNER/REPO')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '0')}) "
            "is attached to this workflow run as the `agent-release-gate` artifact.</sub>"
        )
        text += footer
    if len(text) > MAX_BODY:
        text = text[: MAX_BODY - 80].rstrip() + "\n\n_…comment truncated; see the workflow artifact for the full report._"
    return text


class GitHubApi:
    def __init__(self, token: str, repository: str, api_url: str = "https://api.github.com") -> None:
        self.token = token
        self.repository = repository
        self.api_url = api_url.rstrip("/")

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = path if path.startswith("http") else f"{self.api_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("User-Agent", USER_AGENT)
        request.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8")
        return json.loads(body) if body else None

    def list_comments(self, pr_number: int) -> list[dict[str, Any]]:
        comments: list[dict[str, Any]] = []
        for page in range(1, 11):  # 10 pages x 100 = 1000 comments is plenty.
            batch = self.request(
                "GET",
                f"/repos/{self.repository}/issues/{pr_number}/comments?per_page=100&page={page}",
            )
            if not isinstance(batch, list) or not batch:
                break
            comments.extend(batch)
            if len(batch) < 100:
                break
        return comments

    def find_bot_comment(self, pr_number: int) -> dict[str, Any] | None:
        for comment in self.list_comments(pr_number):
            user = comment.get("user") or {}
            if user.get("type") == "Bot" and MARKER in str(comment.get("body", "")):
                return comment
        return None

    def upsert_comment(self, pr_number: int, body: str) -> str:
        existing = self.find_bot_comment(pr_number)
        if existing is not None:
            updated = self.request("PATCH", f"/repos/{self.repository}/issues/comments/{existing['id']}", {"body": body})
            return f"updated comment {existing['id']}" if updated is not None else f"updated comment {existing['id']}"
        created = self.request("POST", f"/repos/{self.repository}/issues/{pr_number}/comments", {"body": body})
        return f"created comment {created.get('id', '?')}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upsert the Agent Release Gate comment on a pull request")
    parser.add_argument("--summary", required=True, help="Path to the markdown summary")
    parser.add_argument("--report", help="Path to the JSON report (optional)")
    parser.add_argument("--pr-number", type=int, default=None)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    parser.add_argument("--dry-run", action="store_true", help="Print the body instead of calling the API")
    args = parser.parse_args(argv)

    summary_path = Path(args.summary)
    if not summary_path.is_file():
        print(f"warning: summary file not found, skipping comment: {summary_path}", file=sys.stderr)
        return 0
    summary = summary_path.read_text(encoding="utf-8", errors="replace")
    report = None
    if args.report and Path(args.report).is_file():
        try:
            report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report = None
    body = build_body(summary, report)
    if args.dry_run:
        print(body)
        return 0

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token or not args.repo or not args.pr_number:
        print("warning: GITHUB_TOKEN, repository or PR number missing; skipping PR comment", file=sys.stderr)
        return 0

    api = GitHubApi(token, args.repo, args.api_url)
    try:
        print(api.upsert_comment(args.pr_number, body))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        # Read-only tokens (common on fork pull requests) cannot write comments.
        if exc.code in (401, 403, 404, 422):
            print(f"warning: PR comment not written (HTTP {exc.code}): {detail}", file=sys.stderr)
            return 0
        print(f"error: PR comment failed (HTTP {exc.code}): {detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"error: PR comment failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
