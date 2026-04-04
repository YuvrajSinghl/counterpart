"""
tests/test_mcp.py
Tests for MCP server formatters and notion reader parsing.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from unittest.mock import MagicMock, patch
from counterpart.core.models import ProjectConfig
from counterpart.mcp.server import (
    _format_project_list,
    _format_blockers,
    _format_in_progress,
    _format_decisions,
    _format_search,
    _format_full_status,
)
from counterpart.notion.reader import NotionReader, SECTION_KEYS


# ── Fixtures ──────────────────────────────────────────────────────────────

def make_project(notion_page_id="page123", **kwargs) -> ProjectConfig:
    defaults = dict(
        id="auth-service",
        name="Auth Service",
        description="JWT auth system",
        github_repos=["org/auth"],
        gmail_keywords=["auth"],
        notion_page_id=notion_page_id,
    )
    defaults.update(kwargs)
    return ProjectConfig(**defaults)


# ── Formatter tests ────────────────────────────────────────────────────────

class TestFormatters:
    def test_format_project_list_empty(self):
        result = _format_project_list({})
        assert "No projects" in result

    def test_format_project_list_with_projects(self):
        projects = {"auth-service": make_project()}
        result = _format_project_list(projects)
        assert "Auth Service" in result
        assert "auth-service" in result
        assert "JWT auth system" in result

    def test_format_project_list_no_notion_page(self):
        projects = {"auth-service": make_project(notion_page_id="")}
        result = _format_project_list(projects)
        assert "run ingestion" in result

    def test_format_blockers_empty(self):
        result = _format_blockers("Auth Service", [])
        assert "No current blockers" in result

    def test_format_blockers_with_items(self):
        blockers = ["Waiting on staging env", "DB migration pending approval"]
        result = _format_blockers("Auth Service", blockers)
        assert "Waiting on staging env" in result
        assert "DB migration" in result

    def test_format_in_progress_empty(self):
        result = _format_in_progress("Auth", [], [])
        assert "Nothing in progress" in result

    def test_format_in_progress_with_items(self):
        result = _format_in_progress(
            "Auth",
            biz=["Vendor contract negotiation"],
            eng=["Implementing refresh tokens"],
        )
        assert "Vendor contract" in result
        assert "refresh tokens" in result

    def test_format_decisions(self):
        result = _format_decisions(
            "Auth",
            biz_done=["Use Stripe for billing"],
            biz_wip=["Evaluating SSO providers"],
            eng_done=["Chose PostgreSQL"],
            eng_wip=["Reviewing caching strategy"],
        )
        assert "Stripe" in result
        assert "SSO" in result
        assert "PostgreSQL" in result
        assert "caching" in result

    def test_format_search_no_results(self):
        result = _format_search("Auth", "kubernetes", [])
        assert "No results" in result
        assert "kubernetes" in result

    def test_format_search_with_results(self):
        matches = [
            "[engineering_done] Deployed to k8s cluster",
            "[blockers] k8s node scaling issue",
        ]
        result = _format_search("Auth", "k8s", matches)
        assert "2 result(s)" in result
        assert "k8s cluster" in result

    def test_format_full_status_structure(self):
        data = {
            "last_synced": "2026-04-04 10:00 UTC",
            "sections": {
                "blockers": ["DB down"],
                "business_in_progress": ["Contract review"],
                "business_done": ["Budget approved"],
                "engineering_in_progress": ["Auth refactor"],
                "engineering_done": ["Login endpoint"],
                "engineering_blocked": [],
            }
        }
        result = _format_full_status("Auth Service", data)
        assert "Auth Service" in result
        assert "DB down" in result
        assert "Contract review" in result
        assert "Auth refactor" in result
        assert "2026-04-04" in result


# ── Notion reader tests ────────────────────────────────────────────────────

class TestNotionReader:
    def _make_reader(self):
        with patch("counterpart.notion.reader.Client"):
            reader = NotionReader(api_key="secret_test")
        return reader

    def test_section_keys_complete(self):
        # Verify all expected sections are mapped
        assert "business_in_progress" in SECTION_KEYS.values()
        assert "engineering_done" in SECTION_KEYS.values()
        assert "blockers" in SECTION_KEYS.values()
        assert "activity" in SECTION_KEYS.values()

    def test_block_text_extraction(self):
        block = {
            "type": "bulleted_list_item",
            "bulleted_list_item": {
                "rich_text": [
                    {"plain_text": "Hello "},
                    {"plain_text": "world"},
                ]
            }
        }
        result = NotionReader._block_text(block)
        assert result == "Hello world"

    def test_parse_sections_groups_correctly(self):
        reader = self._make_reader()
        blocks = [
            # Engineering Done heading
            {
                "id": "b1",
                "type": "heading_2",
                "heading_2": {"rich_text": [{"plain_text": "✅ Engineering — Done"}]},
            },
            # Two bullet items under it
            {
                "id": "b2",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": [{"plain_text": "Implemented login"}]},
            },
            {
                "id": "b3",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": [{"plain_text": "Added JWT support"}]},
            },
            # Blockers heading
            {
                "id": "b4",
                "type": "heading_2",
                "heading_2": {"rich_text": [{"plain_text": "🚨 Blockers"}]},
            },
            {
                "id": "b5",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": [{"plain_text": "Waiting on DB creds"}]},
            },
        ]
        sections = reader._parse_sections(blocks)
        assert len(sections["engineering_done"]) == 2
        assert "Implemented login" in sections["engineering_done"]
        assert len(sections["blockers"]) == 1
        assert "Waiting on DB creds" in sections["blockers"][0]

    def test_parse_sections_skips_placeholder(self):
        reader = self._make_reader()
        blocks = [
            {
                "id": "b1",
                "type": "heading_2",
                "heading_2": {"rich_text": [{"plain_text": "🚨 Blockers"}]},
            },
            {
                "id": "b2",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": [{"plain_text": "— No entries yet —"}]},
            },
        ]
        sections = reader._parse_sections(blocks)
        assert sections["blockers"] == []

    def test_parse_callouts(self):
        reader = self._make_reader()
        blocks = [
            {
                "type": "callout",
                "callout": {"rich_text": [{"plain_text": "This is the auth service description"}]},
            },
            {
                "type": "callout",
                "callout": {"rich_text": [{"plain_text": "Last synced: 2026-04-04 10:00 UTC"}]},
            },
        ]
        desc, synced = reader._parse_callouts(blocks)
        assert "auth service description" in desc
        assert "2026-04-04" in synced

    def test_get_page_title(self):
        page = {
            "properties": {
                "title": {
                    "title": [
                        {"plain_text": "Auth "},
                        {"plain_text": "Service"},
                    ]
                }
            }
        }
        assert NotionReader._get_page_title(page) == "Auth Service"

    def test_get_page_title_missing(self):
        assert NotionReader._get_page_title({}) == "Untitled"

    def test_search_project(self):
        reader = self._make_reader()
        mock_data = {
            "sections": {
                "engineering_done": ["Deployed refresh token endpoint", "Added rate limiting"],
                "blockers": ["Waiting on staging environment for token testing"],
                "business_in_progress": ["Evaluating pricing model"],
            }
        }
        with patch.object(reader, "get_project_summary", return_value=mock_data):
            results = reader.search_project("page123", "token")
        assert len(results) == 2
        assert any("refresh token" in r for r in results)
        assert any("token testing" in r for r in results)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
