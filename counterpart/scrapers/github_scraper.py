"""
counterpart/scrapers/github_scraper.py

Scrapes GitHub cloud API for commits and PRs.
Uses GitHub REST API v3 — no local git required.
Requires a personal access token with read:repo scope.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from counterpart.core.models import Signal, SignalType

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


class GitHubScraper:
    def __init__(self, token: str, lookback_hours: int = 6):
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self.lookback_hours = lookback_hours
        self.since = (
            datetime.now(tz=timezone.utc) - timedelta(hours=lookback_hours)
        ).isoformat()

    def scrape(self, repo: str, project_id: str) -> list[Signal]:
        """Scrape a single repo (format: 'owner/repo')."""
        signals = []
        signals.extend(self._scrape_commits(repo, project_id))
        signals.extend(self._scrape_prs(repo, project_id))
        logger.info("GitHub: %d signals from %s", len(signals), repo)
        return signals

    def scrape_many(self, repos: list[str], project_id: str) -> list[Signal]:
        signals = []
        for repo in repos:
            try:
                signals.extend(self.scrape(repo, project_id))
            except Exception as e:
                logger.error("Failed to scrape repo %s: %s", repo, e)
        return signals

    # ── Commits ───────────────────────────────────────────────────────────

    def _scrape_commits(self, repo: str, project_id: str) -> list[Signal]:
        signals = []
        url = f"{GITHUB_API}/repos/{repo}/commits"
        params = {"since": self.since, "per_page": 50}

        try:
            with httpx.Client(headers=self.headers, timeout=15) as client:
                resp = client.get(url, params=params)
                if resp.status_code == 404:
                    logger.warning("Repo not found: %s", repo)
                    return signals
                resp.raise_for_status()
                commits = resp.json()
        except httpx.HTTPError as e:
            logger.error("GitHub commits API error for %s: %s", repo, e)
            return signals

        for commit in commits:
            sig = self._commit_to_signal(commit, repo, project_id)
            if sig:
                signals.append(sig)

        return signals

    def _commit_to_signal(self, commit: dict, repo: str, project_id: str) -> Optional[Signal]:
        try:
            sha = commit["sha"][:8]
            msg = commit["commit"]["message"].strip()
            first_line = msg.splitlines()[0][:200]
            author = (
                commit.get("author", {}) or {}
            ).get("login") or commit["commit"]["author"]["name"]
            ts_str = commit["commit"]["author"]["date"]
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            url = commit.get("html_url", "")

            return Signal(
                type=SignalType.COMMIT,
                source="github",
                project_id=project_id,
                timestamp=ts,
                summary=first_line,
                raw_title=first_line,
                author=author,
                url=url,
            )
        except (KeyError, ValueError) as e:
            logger.debug("Could not parse commit: %s", e)
            return None

    # ── Pull Requests ─────────────────────────────────────────────────────

    def _scrape_prs(self, repo: str, project_id: str) -> list[Signal]:
        signals = []
        since_dt = datetime.fromisoformat(self.since)

        for state in ("open", "closed"):
            url = f"{GITHUB_API}/repos/{repo}/pulls"
            params = {"state": state, "sort": "updated", "direction": "desc", "per_page": 30}

            try:
                with httpx.Client(headers=self.headers, timeout=15) as client:
                    resp = client.get(url, params=params)
                    if resp.status_code == 404:
                        return signals
                    resp.raise_for_status()
                    prs = resp.json()
            except httpx.HTTPError as e:
                logger.error("GitHub PRs API error for %s: %s", repo, e)
                continue

            for pr in prs:
                updated_at = datetime.fromisoformat(
                    pr["updated_at"].replace("Z", "+00:00")
                )
                if updated_at < since_dt:
                    break  # sorted by updated desc, safe to stop

                sig = self._pr_to_signal(pr, project_id)
                if sig:
                    signals.append(sig)

        return signals

    def _pr_to_signal(self, pr: dict, project_id: str) -> Optional[Signal]:
        try:
            number = pr["number"]
            title = pr["title"].strip()
            author = (pr.get("user") or {}).get("login", "unknown")
            url = pr.get("html_url", "")
            state = pr.get("state", "open")
            merged = pr.get("merged_at") is not None

            if merged:
                signal_type = SignalType.PR_MERGED
                ts_str = pr["merged_at"]
            elif state == "closed":
                signal_type = SignalType.PR_CLOSED
                ts_str = pr["closed_at"]
            else:
                signal_type = SignalType.PR_OPENED
                ts_str = pr["updated_at"]

            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            summary = f"PR #{number}: {title}"

            # Include body snippet for LLM judge context
            body = (pr.get("body") or "").strip()[:500]
            detail = f"{summary}\n{body}" if body else summary

            return Signal(
                type=signal_type,
                source="github",
                project_id=project_id,
                timestamp=ts,
                summary=detail,
                raw_title=summary,
                author=author,
                url=url,
            )
        except (KeyError, ValueError) as e:
            logger.debug("Could not parse PR: %s", e)
            return None
