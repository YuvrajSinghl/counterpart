"""
counterpart/mcp/server.py

Platform-agnostic MCP server that exposes Counterpart project memory
as tools queryable from Claude Code, GitHub Copilot, or any MCP client.

Tools exposed:
  - list_projects          → list all configured projects
  - get_project_status     → full structured summary of a project
  - get_blockers           → all current blockers for a project
  - get_in_progress        → what is actively being worked on
  - get_decisions          → business and engineering decisions
  - search_project         → full-text search across a project's memory

Run:
  python -m counterpart.mcp.server
  python -m counterpart.mcp.server --config path/to/counterpart.yaml

Then in Claude Code's mcp_config.json:
  {
    "mcpServers": {
      "counterpart": {
        "command": "python",
        "args": ["-m", "counterpart.mcp.server"],
        "cwd": "/path/to/counterpart"
      }
    }
  }
"""
import argparse
import logging
import sys
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool
import mcp.types as types

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("counterpart.mcp")


def build_server(config_path: str = "counterpart.yaml") -> Server:
    from counterpart.core.config import load_config
    from counterpart.notion.reader import NotionReader

    config = load_config(config_path)
    reader = NotionReader(api_key=config.notion_api_key)

    # Build project lookup: id → ProjectConfig
    projects = {p.id: p for p in config.projects}

    server = Server("counterpart")

    # ── Tool definitions ──────────────────────────────────────────────────

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name="list_projects",
                description="List all projects tracked by Counterpart with their IDs and descriptions.",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            ),
            Tool(
                name="get_project_status",
                description=(
                    "Get the full structured status of a project — "
                    "business context, engineering progress, and blockers. "
                    "Use this when someone asks 'what's the status of X' or "
                    "'catch me up on project Y'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "project_id": {
                            "type": "string",
                            "description": "The project ID (use list_projects to find IDs)",
                        }
                    },
                    "required": ["project_id"],
                },
            ),
            Tool(
                name="get_blockers",
                description=(
                    "Get all current blockers for a project. "
                    "Use when someone asks 'what is blocking X' or "
                    "'what's stuck on project Y'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"}
                    },
                    "required": ["project_id"],
                },
            ),
            Tool(
                name="get_in_progress",
                description=(
                    "Get everything currently in progress for a project — "
                    "both business and engineering work. "
                    "Use when someone asks 'what is being worked on' or "
                    "'what's active on project X'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"}
                    },
                    "required": ["project_id"],
                },
            ),
            Tool(
                name="get_decisions",
                description=(
                    "Get business and engineering decisions for a project — "
                    "both done and in-progress. "
                    "Use when someone asks 'what decisions were made' or "
                    "'what was decided about X'."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"}
                    },
                    "required": ["project_id"],
                },
            ),
            Tool(
                name="search_project",
                description=(
                    "Search across all content in a project's memory for a keyword or phrase. "
                    "Use when someone asks about a specific topic, person, or decision "
                    "within a project."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "project_id": {"type": "string"},
                        "query": {
                            "type": "string",
                            "description": "Search term or phrase",
                        },
                    },
                    "required": ["project_id", "query"],
                },
            ),
        ]

    # ── Tool handlers ─────────────────────────────────────────────────────

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[TextContent]:
        try:
            if name == "list_projects":
                return [TextContent(
                    type="text",
                    text=_format_project_list(projects),
                )]

            project_id = arguments.get("project_id", "")
            project = projects.get(project_id)

            if not project:
                return [TextContent(
                    type="text",
                    text=f"Project '{project_id}' not found. Use list_projects to see available projects.",
                )]

            if not project.notion_page_id:
                return [TextContent(
                    type="text",
                    text=f"Project '{project_id}' has no Notion page yet. Run ingestion first: python -m counterpart.main --once",
                )]

            if name == "get_project_status":
                data = reader.get_project_summary(project.notion_page_id)
                return [TextContent(type="text", text=_format_full_status(project.name, data))]

            elif name == "get_blockers":
                blockers = reader.get_blockers(project.notion_page_id)
                return [TextContent(type="text", text=_format_blockers(project.name, blockers))]

            elif name == "get_in_progress":
                data = reader.get_project_summary(project.notion_page_id)
                sections = data.get("sections", {})
                biz = sections.get("business_in_progress", [])
                eng = sections.get("engineering_in_progress", [])
                return [TextContent(type="text", text=_format_in_progress(project.name, biz, eng))]

            elif name == "get_decisions":
                data = reader.get_project_summary(project.notion_page_id)
                sections = data.get("sections", {})
                biz_done = sections.get("business_done", [])
                biz_wip = sections.get("business_in_progress", [])
                eng_done = sections.get("engineering_done", [])
                eng_wip = sections.get("engineering_in_progress", [])
                return [TextContent(type="text", text=_format_decisions(
                    project.name, biz_done, biz_wip, eng_done, eng_wip
                ))]

            elif name == "search_project":
                query = arguments.get("query", "")
                matches = reader.search_project(project.notion_page_id, query)
                return [TextContent(type="text", text=_format_search(project.name, query, matches))]

            else:
                return [TextContent(type="text", text=f"Unknown tool: {name}")]

        except Exception as e:
            logger.error("Tool '%s' failed: %s", name, e)
            return [TextContent(type="text", text=f"Error running {name}: {e}")]

    return server


# ── Formatters ────────────────────────────────────────────────────────────

def _format_project_list(projects: dict) -> str:
    if not projects:
        return "No projects configured. Edit counterpart.yaml to add projects."
    lines = ["# Counterpart — Tracked Projects\n"]
    for pid, p in projects.items():
        lines.append(f"**{p.name}** (id: `{pid}`)")
        if p.description:
            lines.append(f"  {p.description}")
        notion_status = f"Notion page: {p.notion_page_id}" if p.notion_page_id else "Notion page: not yet created (run ingestion)"
        lines.append(f"  {notion_status}\n")
    return "\n".join(lines)


def _format_full_status(name: str, data: dict) -> str:
    sections = data.get("sections", {})
    last_synced = data.get("last_synced", "unknown")
    lines = [f"# {name} — Project Status", f"*Last synced: {last_synced}*\n"]

    def add_section(heading: str, key: str):
        entries = sections.get(key, [])
        lines.append(f"## {heading}")
        if entries:
            for e in entries:
                lines.append(f"- {e}")
        else:
            lines.append("- No entries")
        lines.append("")

    add_section("🚨 Blockers", "blockers")
    add_section("🔄 Business — In Progress", "business_in_progress")
    add_section("✅ Business — Done", "business_done")
    add_section("🔄 Engineering — In Progress", "engineering_in_progress")
    add_section("✅ Engineering — Done", "engineering_done")
    add_section("🚫 Blocked", "engineering_blocked")

    return "\n".join(lines)


def _format_blockers(name: str, blockers: list[str]) -> str:
    if not blockers:
        return f"✅ No current blockers found for **{name}**."
    lines = [f"# {name} — Blockers\n"]
    for b in blockers:
        lines.append(f"- {b}")
    return "\n".join(lines)


def _format_in_progress(name: str, biz: list[str], eng: list[str]) -> str:
    lines = [f"# {name} — In Progress\n"]
    lines.append("## Business")
    lines.extend([f"- {e}" for e in biz] or ["- Nothing in progress"])
    lines.append("\n## Engineering")
    lines.extend([f"- {e}" for e in eng] or ["- Nothing in progress"])
    return "\n".join(lines)


def _format_decisions(
    name: str,
    biz_done: list, biz_wip: list,
    eng_done: list, eng_wip: list,
) -> str:
    lines = [f"# {name} — Decisions\n"]
    lines.append("## Business Decisions — Done")
    lines.extend([f"- {e}" for e in biz_done] or ["- None recorded"])
    lines.append("\n## Business Decisions — In Discussion")
    lines.extend([f"- {e}" for e in biz_wip] or ["- None recorded"])
    lines.append("\n## Engineering Decisions — Done")
    lines.extend([f"- {e}" for e in eng_done] or ["- None recorded"])
    lines.append("\n## Engineering Decisions — In Progress")
    lines.extend([f"- {e}" for e in eng_wip] or ["- None recorded"])
    return "\n".join(lines)


def _format_search(name: str, query: str, matches: list[str]) -> str:
    if not matches:
        return f"No results found for '{query}' in **{name}**."
    lines = [f"# {name} — Search: '{query}'\n", f"{len(matches)} result(s) found:\n"]
    for m in matches:
        lines.append(f"- {m}")
    return "\n".join(lines)


# ── Entry point ───────────────────────────────────────────────────────────

async def main(config_path: str):
    server = build_server(config_path)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    import asyncio

    parser = argparse.ArgumentParser(description="Counterpart MCP server")
    parser.add_argument("--config", default="counterpart.yaml")
    args = parser.parse_args()

    if not Path(args.config).exists():
        print(f"Config not found: {args.config}", file=sys.stderr)
        sys.exit(1)

    asyncio.run(main(args.config))
