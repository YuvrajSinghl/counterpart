"""
counterpart/notion/writer.py

Writes structured project memory to Notion.
Each project gets one Notion page with this structure:

# Project Name
## Business Context
### Done | In Progress | Blocked
## Engineering Context
### Done | In Progress | Blocked
## Blockers

Uses Notion API to append blocks — does NOT rewrite the whole page.
Page is created automatically on first run if notion_page_id is empty.
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from notion_client import Client

from counterpart.core.models import ContextType, ProjectConfig, Signal, StatusType

logger = logging.getLogger(__name__)

# Maps (context_type, status) → heading text
_SECTION_HEADINGS = {
    (ContextType.BUSINESS, StatusType.DONE):        "✅ Business — Done",
    (ContextType.BUSINESS, StatusType.IN_PROGRESS): "🔄 Business — In Progress",
    (ContextType.BUSINESS, StatusType.BLOCKED):     "🚫 Business — Blocked",
    (ContextType.ENGINEERING, StatusType.DONE):        "✅ Engineering — Done",
    (ContextType.ENGINEERING, StatusType.IN_PROGRESS): "🔄 Engineering — In Progress",
    (ContextType.ENGINEERING, StatusType.BLOCKED):     "🚫 Engineering — Blocked",
    (ContextType.BLOCKER, None):                    "🚨 Blockers",
    (ContextType.BLOCKER, StatusType.BLOCKED):      "🚨 Blockers",
}

_PAGE_TEMPLATE_SECTIONS = [
    "🔄 Business — In Progress",
    "✅ Business — Done",
    "🚫 Business — Blocked",
    "🔄 Engineering — In Progress",
    "✅ Engineering — Done",
    "🚫 Engineering — Blocked",
    "🚨 Blockers",
    "📋 Activity Feed",
]


class NotionWriter:
    def __init__(self, api_key: str, parent_page_id: str):
        self.client = Client(auth=api_key)
        self.parent_page_id = parent_page_id

    def ensure_project_page(self, project: ProjectConfig) -> str:
        """
        Returns the Notion page ID for the project.
        Creates the page if it doesn't exist yet.
        Updates project.notion_page_id in place.
        """
        if project.notion_page_id:
            return project.notion_page_id

        logger.info("Creating Notion page for project: %s", project.name)
        page_id = self._create_project_page(project)
        project.notion_page_id = page_id
        logger.info("Created Notion page %s for project '%s'", page_id, project.name)
        return page_id

    def write_signals(self, project: ProjectConfig, signals: list[Signal]) -> int:
        """
        Append signals to the project's Notion page.
        Returns number of entries written.
        """
        if not signals:
            return 0

        page_id = self.ensure_project_page(project)
        count = 0

        # Group signals by section
        by_section: dict[str, list[Signal]] = {}
        for signal in signals:
            heading = self._resolve_heading(signal)
            by_section.setdefault(heading, []).append(signal)

        # Append to each section
        for heading, section_signals in by_section.items():
            try:
                self._append_to_section(page_id, heading, section_signals)
                count += len(section_signals)
            except Exception as e:
                logger.error("Failed to write to section '%s': %s", heading, e)

        # Update last-synced callout
        self._update_sync_timestamp(page_id)

        logger.info("Notion: wrote %d entries to '%s'", count, project.name)
        return count

    # ── Page creation ─────────────────────────────────────────────────────

    def _create_project_page(self, project: ProjectConfig) -> str:
        """Create a fully structured project page in Notion."""
        children = []

        # Project description callout
        children.append({
            "object": "block",
            "type": "callout",
            "callout": {
                "rich_text": [{"type": "text", "text": {"content": project.description}}],
                "icon": {"type": "emoji", "emoji": "📌"},
                "color": "gray_background",
            }
        })

        # Last synced callout
        children.append({
            "object": "block",
            "type": "callout",
            "callout": {
                "rich_text": [{"type": "text", "text": {
                    "content": f"Last synced: {self._now_str()}"
                }}],
                "icon": {"type": "emoji", "emoji": "🔄"},
                "color": "blue_background",
            }
        })

        children.append({"object": "block", "type": "divider", "divider": {}})

        # Sections
        for section_heading in _PAGE_TEMPLATE_SECTIONS:
            children.append({
                "object": "block",
                "type": "heading_2",
                "heading_2": {
                    "rich_text": [{"type": "text", "text": {"content": section_heading}}],
                }
            })
            # Placeholder so section isn't empty
            children.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [{"type": "text", "text": {
                        "content": "— No entries yet —",
                    }, "annotations": {"color": "gray"}}]
                }
            })

        response = self.client.pages.create(
            parent={"page_id": self.parent_page_id},
            properties={
                "title": [{"type": "text", "text": {"content": project.name}}]
            },
            children=children,
        )
        return response["id"]

    # ── Signal writing ────────────────────────────────────────────────────

    def _append_to_section(self, page_id: str, heading: str, signals: list[Signal]):
        """Find the heading block and append bullet entries after it."""
        # Get all blocks on the page
        blocks = self._get_all_blocks(page_id)

        # Find the target heading block
        heading_block_id = None
        for block in blocks:
            if block["type"] in ("heading_2", "heading_3"):
                text = self._block_text(block)
                if text.strip() == heading.strip():
                    heading_block_id = block["id"]
                    break

        position = None
        if not heading_block_id:
            logger.warning("Section heading not found: '%s' — appending to page end", heading)
            target_id = page_id
        else:
            target_id = page_id
            position = {
                "type": "after_block",
                "after_block": {"id": heading_block_id},
            }

        # Build bullet blocks for each signal
        new_blocks = [self._signal_to_block(s) for s in signals]

        kwargs = {"block_id": target_id, "children": new_blocks}
        if position is not None:
            kwargs["position"] = position

        self.client.blocks.children.append(**kwargs)

    def _signal_to_block(self, signal: Signal) -> dict:
        ts = signal.timestamp.strftime("%Y-%m-%d %H:%M")
        author = f" · {signal.author}" if signal.author else ""
        source_tag = f"[{signal.source}]"
        text = f"{source_tag} {ts}{author} — {signal.summary}"

        rich_text = [{"type": "text", "text": {"content": text[:2000]}}]

        # Add URL link if available and it's a real URL
        if signal.url and signal.url.startswith("http"):
            rich_text.append({
                "type": "text",
                "text": {"content": " ↗", "link": {"url": signal.url}},
                "annotations": {"color": "blue"},
            })

        return {
            "object": "block",
            "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": rich_text},
        }

    # ── Sync timestamp ────────────────────────────────────────────────────

    def _update_sync_timestamp(self, page_id: str):
        """Update the 'Last synced' callout block."""
        blocks = self._get_all_blocks(page_id)
        for block in blocks:
            if block["type"] == "callout":
                text = self._block_text(block)
                if "Last synced" in text:
                    self.client.blocks.update(
                        block_id=block["id"],
                        callout={
                            "rich_text": [{"type": "text", "text": {
                                "content": f"Last synced: {self._now_str()}"
                            }}],
                            "icon": {"type": "emoji", "emoji": "🔄"},
                            "color": "blue_background",
                        }
                    )
                    break

    # ── Helpers ───────────────────────────────────────────────────────────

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
    def _block_text(block: dict) -> str:
        btype = block.get("type", "")
        content = block.get(btype, {})
        rich_text = content.get("rich_text", [])
        return "".join(rt.get("plain_text", "") for rt in rich_text)

    @staticmethod
    def _resolve_heading(signal: Signal) -> str:
        key = (signal.context_type, signal.status)
        if key in _SECTION_HEADINGS:
            return _SECTION_HEADINGS[key]
        # Fallback
        if signal.context_type == ContextType.BLOCKER:
            return "🚨 Blockers"
        return "📋 Activity Feed"

    @staticmethod
    def _now_str() -> str:
        return datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
