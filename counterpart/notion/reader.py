"""
counterpart/notion/reader.py

Reads structured project data from Notion pages.
Used by the MCP server to answer queries.
"""
import logging
from typing import Optional

from notion_client import Client

logger = logging.getLogger(__name__)

# Section headings we write — used to bucket content when reading back
SECTION_KEYS = {
    "🔄 Business — In Progress": "business_in_progress",
    "✅ Business — Done":         "business_done",
    "🚫 Business — Blocked":      "business_blocked",
    "🔄 Engineering — In Progress": "engineering_in_progress",
    "✅ Engineering — Done":        "engineering_done",
    "🚫 Engineering — Blocked":     "engineering_blocked",
    "🚨 Blockers":                 "blockers",
    "📋 Activity Feed":            "activity",
}


class NotionReader:
    def __init__(self, api_key: str):
        self.client = Client(auth=api_key)

    def get_project_summary(self, page_id: str) -> dict:
        """
        Returns all sections of a project page as a structured dict.
        {
          "title": "Auth Service",
          "description": "...",
          "last_synced": "...",
          "sections": {
            "business_in_progress": ["entry1", "entry2"],
            "engineering_done": [...],
            "blockers": [...],
            ...
          }
        }
        """
        try:
            page = self.client.pages.retrieve(page_id)
            title = self._get_page_title(page)
        except Exception as e:
            logger.error("Could not retrieve page %s: %s", page_id, e)
            return {}

        blocks = self._get_all_blocks(page_id)
        sections = self._parse_sections(blocks)
        description, last_synced = self._parse_callouts(blocks)

        return {
            "title": title,
            "description": description,
            "last_synced": last_synced,
            "sections": sections,
        }

    def get_blockers(self, page_id: str) -> list[str]:
        data = self.get_project_summary(page_id)
        return data.get("sections", {}).get("blockers", [])

    def get_section(self, page_id: str, section_key: str) -> list[str]:
        data = self.get_project_summary(page_id)
        return data.get("sections", {}).get(section_key, [])

    def search_project(self, page_id: str, query: str) -> list[str]:
        """Full-text search across all sections."""
        data = self.get_project_summary(page_id)
        query_lower = query.lower()
        matches = []
        for section_key, entries in data.get("sections", {}).items():
            for entry in entries:
                if query_lower in entry.lower():
                    matches.append(f"[{section_key}] {entry}")
        return matches

    # ── internal ──────────────────────────────────────────────────────────

    def _parse_sections(self, blocks: list[dict]) -> dict[str, list[str]]:
        sections: dict[str, list[str]] = {v: [] for v in SECTION_KEYS.values()}
        current_section = None

        for block in blocks:
            btype = block.get("type", "")

            # Check if this is a section heading
            if btype in ("heading_2", "heading_3"):
                text = self._block_text(block).strip()
                current_section = SECTION_KEYS.get(text)
                continue

            # Collect bullet items under current section
            if current_section and btype == "bulleted_list_item":
                text = self._block_text(block).strip()
                if text and text != "— No entries yet —":
                    sections[current_section].append(text)

        return sections

    def _parse_callouts(self, blocks: list[dict]) -> tuple[str, str]:
        description = ""
        last_synced = ""
        for block in blocks:
            if block.get("type") == "callout":
                text = self._block_text(block)
                if "Last synced" in text:
                    last_synced = text.replace("Last synced:", "").strip()
                elif not description:
                    description = text.strip()
        return description, last_synced

    def _get_all_blocks(self, page_id: str) -> list[dict]:
        blocks = []
        cursor = None
        while True:
            kwargs = {"block_id": page_id, "page_size": 100}
            if cursor:
                kwargs["start_cursor"] = cursor
            resp = self.client.blocks.children.list(**kwargs)
            blocks.extend(resp.get("results", []))
            if not resp.get("has_more"):
                break
            cursor = resp.get("next_cursor")
        return blocks

    @staticmethod
    def _get_page_title(page: dict) -> str:
        try:
            title_prop = page["properties"]["title"]["title"]
            return "".join(t["plain_text"] for t in title_prop)
        except (KeyError, IndexError):
            return "Untitled"

    @staticmethod
    def _block_text(block: dict) -> str:
        btype = block.get("type", "")
        content = block.get(btype, {})
        rich_text = content.get("rich_text", [])
        return "".join(rt.get("plain_text", "") for rt in rich_text)
