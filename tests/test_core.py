"""
tests/test_core.py
Tests for config, models, llm_judge, notion writer, and github scraper.
Run: python -m pytest tests/ -v
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from counterpart.core.models import (
    Signal, SignalType, ContextType, StatusType,
    ProjectConfig, LLMConfig, AppConfig,
)
from counterpart.core.config import load_config
from counterpart.notion.writer import NotionWriter


# ── Fixtures ──────────────────────────────────────────────────────────────

def make_signal(**kwargs) -> Signal:
    defaults = dict(
        type=SignalType.COMMIT,
        source="github",
        project_id="auth-service",
        timestamp=datetime.now(tz=timezone.utc),
        summary="feat: add refresh token endpoint",
        raw_title="feat: add refresh token endpoint",
        author="alice",
        url="https://github.com/org/repo/commit/abc123",
    )
    defaults.update(kwargs)
    return Signal(**defaults)


def make_project(**kwargs) -> ProjectConfig:
    defaults = dict(
        id="auth-service",
        name="Auth Service",
        description="JWT authentication service",
        github_repos=["org/auth-service"],
        gmail_keywords=["auth service", "jwt"],
        notion_page_id="",
    )
    defaults.update(kwargs)
    return ProjectConfig(**defaults)


# ── Model tests ────────────────────────────────────────────────────────────

class TestModels:
    def test_signal_defaults(self):
        s = make_signal()
        assert s.relevant is True
        assert s.context_type is None
        assert s.status is None

    def test_context_type_values(self):
        assert ContextType.BUSINESS.value == "business"
        assert ContextType.ENGINEERING.value == "engineering"
        assert ContextType.BLOCKER.value == "blocker"

    def test_status_type_values(self):
        assert StatusType.DONE.value == "done"
        assert StatusType.IN_PROGRESS.value == "in_progress"
        assert StatusType.BLOCKED.value == "blocked"


# ── Config tests ───────────────────────────────────────────────────────────

class TestConfig:
    def test_missing_config_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_config(str(tmp_path / "nonexistent.yaml"))

    def test_loads_valid_config(self, tmp_path):
        cfg_file = tmp_path / "counterpart.yaml"
        cfg_file.write_text("""
llm:
  base_url: "https://api.openai.com/v1"
  api_key: "sk-test"
  model: "gpt-4o"
github:
  token: "ghp_test"
gmail:
  credentials_file: "creds.json"
  token_file: "token.json"
notion:
  api_key: "secret_test"
  parent_page_id: "abc123"
schedule:
  interval_hours: 6
projects:
  - id: "test-project"
    name: "Test Project"
    description: "A test"
    github_repos: ["org/repo"]
    gmail_keywords: ["test project"]
    notion_page_id: ""
""")
        config = load_config(str(cfg_file))
        assert config.llm.model == "gpt-4o"
        assert config.github_token == "ghp_test"
        assert config.schedule_interval_hours == 6
        assert len(config.projects) == 1
        assert config.projects[0].id == "test-project"

    def test_env_override(self, tmp_path, monkeypatch):
        cfg_file = tmp_path / "counterpart.yaml"
        cfg_file.write_text("""
llm:
  base_url: "https://api.openai.com/v1"
  api_key: "sk-from-file"
  model: "gpt-4o"
github:
  token: "ghp_from_file"
gmail:
  credentials_file: "creds.json"
  token_file: "token.json"
notion:
  api_key: "secret_from_file"
  parent_page_id: "abc"
projects: []
""")
        monkeypatch.setenv("COUNTERPART_GITHUB_TOKEN", "ghp_from_env")
        monkeypatch.setenv("COUNTERPART_LLM_API_KEY", "sk-from-env")
        config = load_config(str(cfg_file))
        assert config.github_token == "ghp_from_env"
        assert config.llm.api_key == "sk-from-env"

    def test_gmail_keywords_lowercased(self, tmp_path):
        cfg_file = tmp_path / "counterpart.yaml"
        cfg_file.write_text("""
llm:
  base_url: "https://api.openai.com/v1"
  api_key: "sk-test"
  model: "gpt-4o"
github:
  token: "ghp_test"
gmail:
  credentials_file: "creds.json"
  token_file: "token.json"
notion:
  api_key: "secret_test"
  parent_page_id: "abc"
projects:
  - id: "p1"
    name: "P1"
    description: "desc"
    github_repos: []
    gmail_keywords: ["Auth Service", "JWT"]
    notion_page_id: ""
""")
        config = load_config(str(cfg_file))
        assert config.projects[0].gmail_keywords == ["auth service", "jwt"]


# ── LLM Judge tests ────────────────────────────────────────────────────────

class TestLLMJudge:
    def _make_judge(self):
        from counterpart.core.llm_judge import LLMJudge
        cfg = LLMConfig(
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
            model="gpt-4o",
        )
        return LLMJudge(cfg)

    def test_judge_marks_relevant(self):
        judge = self._make_judge()
        project = make_project()
        signal = make_signal()

        mock_response = MagicMock()
        mock_response.choices[0].message.content = '{"relevant": true, "context_type": "engineering", "status": "done", "summary": "Added refresh token endpoint"}'

        with patch.object(judge.client.chat.completions, "create", return_value=mock_response):
            result = judge.judge(signal, project)

        assert result.relevant is True
        assert result.context_type == ContextType.ENGINEERING
        assert result.status == StatusType.DONE
        assert result.summary == "Added refresh token endpoint"

    def test_judge_marks_irrelevant(self):
        judge = self._make_judge()
        project = make_project()
        signal = make_signal(summary="HR: office closed Friday")

        mock_response = MagicMock()
        mock_response.choices[0].message.content = '{"relevant": false, "context_type": null, "status": null, "summary": null}'

        with patch.object(judge.client.chat.completions, "create", return_value=mock_response):
            result = judge.judge(signal, project)

        assert result.relevant is False

    def test_judge_handles_bad_json(self):
        judge = self._make_judge()
        project = make_project()
        signal = make_signal()

        mock_response = MagicMock()
        mock_response.choices[0].message.content = "not json at all"

        with patch.object(judge.client.chat.completions, "create", return_value=mock_response):
            result = judge.judge(signal, project)

        assert result.relevant is False

    def test_judge_many_filters_irrelevant(self):
        judge = self._make_judge()
        project = make_project()
        signals = [make_signal(summary=f"signal {i}") for i in range(5)]

        responses = [
            '{"relevant": true, "context_type": "engineering", "status": "done", "summary": "Signal 0"}',
            '{"relevant": false, "context_type": null, "status": null, "summary": null}',
            '{"relevant": true, "context_type": "engineering", "status": "in_progress", "summary": "Signal 2"}',
            '{"relevant": false, "context_type": null, "status": null, "summary": null}',
            '{"relevant": true, "context_type": "blocker", "status": "blocked", "summary": "Signal 4"}',
        ]

        mock_responses = [MagicMock() for _ in responses]
        for m, r in zip(mock_responses, responses):
            m.choices[0].message.content = r

        with patch.object(judge.client.chat.completions, "create", side_effect=mock_responses):
            results = judge.judge_many(signals, project)

        assert len(results) == 3


# ── Notion writer heading resolution ──────────────────────────────────────

class TestNotionHeadingResolution:
    def test_engineering_done(self):
        s = make_signal()
        s.context_type = ContextType.ENGINEERING
        s.status = StatusType.DONE
        heading = NotionWriter._resolve_heading(s)
        assert "Engineering" in heading
        assert "Done" in heading

    def test_business_in_progress(self):
        s = make_signal()
        s.context_type = ContextType.BUSINESS
        s.status = StatusType.IN_PROGRESS
        heading = NotionWriter._resolve_heading(s)
        assert "Business" in heading
        assert "In Progress" in heading

    def test_blocker(self):
        s = make_signal()
        s.context_type = ContextType.BLOCKER
        s.status = StatusType.BLOCKED
        assert "Blocker" in NotionWriter._resolve_heading(s)

    def test_fallback_to_activity(self):
        s = make_signal()
        s.context_type = None
        s.status = None
        assert "Activity" in NotionWriter._resolve_heading(s)


# ── GitHub scraper unit tests ──────────────────────────────────────────────

class TestGitHubScraper:
    def _make_scraper(self):
        from counterpart.scrapers.github_scraper import GitHubScraper
        return GitHubScraper(token="ghp_test", lookback_hours=6)

    def test_commit_parsed(self):
        scraper = self._make_scraper()
        raw = {
            "sha": "abc123def456",
            "commit": {
                "message": "feat: add login endpoint",
                "author": {"name": "Alice", "date": "2026-04-04T10:00:00Z"},
            },
            "author": {"login": "alice"},
            "html_url": "https://github.com/org/repo/commit/abc123",
        }
        signal = scraper._commit_to_signal(raw, "org/repo", "auth-service")
        assert signal is not None
        assert signal.type == SignalType.COMMIT
        assert "add login endpoint" in signal.summary
        assert signal.author == "alice"

    def test_pr_merged_parsed(self):
        scraper = self._make_scraper()
        raw = {
            "number": 42,
            "title": "Add refresh tokens",
            "state": "closed",
            "merged_at": "2026-04-04T10:00:00Z",
            "closed_at": "2026-04-04T10:00:00Z",
            "updated_at": "2026-04-04T10:00:00Z",
            "user": {"login": "alice"},
            "html_url": "https://github.com/org/repo/pull/42",
            "body": "Implements RFC-12 for refresh token support",
        }
        signal = scraper._pr_to_signal(raw, "auth-service")
        assert signal is not None
        assert signal.type == SignalType.PR_MERGED
        assert "PR #42" in signal.summary

    def test_pr_open_parsed(self):
        scraper = self._make_scraper()
        raw = {
            "number": 43,
            "title": "WIP: add rate limiting",
            "state": "open",
            "merged_at": None,
            "closed_at": None,
            "updated_at": "2026-04-04T10:00:00Z",
            "user": {"login": "bob"},
            "html_url": "https://github.com/org/repo/pull/43",
            "body": "",
        }
        signal = scraper._pr_to_signal(raw, "auth-service")
        assert signal.type == SignalType.PR_OPENED

    def test_missing_repo_returns_empty(self):
        scraper = self._make_scraper()
        with patch("counterpart.scrapers.github_scraper.httpx.Client") as mock_client:
            mock_resp = MagicMock()
            mock_resp.status_code = 404
            mock_client.return_value.__enter__.return_value.get.return_value = mock_resp
            result = scraper._scrape_commits("org/nonexistent", "proj")
        assert result == []


# ── Gmail scraper unit tests ───────────────────────────────────────────────

class TestGmailScraper:
    def _make_scraper(self, tmp_path):
        from counterpart.scrapers.gmail_scraper import GmailScraper
        creds = tmp_path / "creds.json"
        creds.write_text("{}")
        return GmailScraper(
            credentials_file=str(creds),
            token_file=str(tmp_path / "token.json"),
            lookback_hours=6,
        )

    def test_is_configured_true(self, tmp_path):
        scraper = self._make_scraper(tmp_path)
        assert scraper.is_configured() is True

    def test_is_configured_false(self, tmp_path):
        from counterpart.scrapers.gmail_scraper import GmailScraper
        scraper = GmailScraper(
            credentials_file=str(tmp_path / "missing.json"),
            token_file=str(tmp_path / "token.json"),
        )
        assert scraper.is_configured() is False

    def test_scrape_returns_empty_when_not_configured(self, tmp_path):
        from counterpart.scrapers.gmail_scraper import GmailScraper
        scraper = GmailScraper(
            credentials_file=str(tmp_path / "missing.json"),
            token_file=str(tmp_path / "token.json"),
        )
        result = scraper.scrape(["auth"], "proj")
        assert result == []

    def test_message_parsed(self, tmp_path):
        scraper = self._make_scraper(tmp_path)
        mock_service = MagicMock()
        mock_service.users().messages().get().execute.return_value = {
            "id": "msg001",
            "snippet": "The auth service deployment is blocked on staging env",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Auth service blocked on staging"},
                    {"name": "From", "value": "bob@company.com"},
                    {"name": "Date", "value": "Sat, 04 Apr 2026 10:00:00 +0000"},
                ]
            }
        }
        signal = scraper._message_to_signal(mock_service, "msg001", "auth-service")
        assert signal is not None
        assert "Auth service blocked" in signal.raw_title
        assert signal.source == "gmail"
        assert signal.project_id == "auth-service"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
