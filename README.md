# Counterpart

> Self-updating project memory. So anyone can pick up when someone is unavailable.

Counterpart scrapes your GitHub repos and Gmail, uses an LLM to classify what's relevant, and writes structured project memory into your Notion workspace — automatically, every 6 hours.

When someone is OOO, their teammate doesn't wait. They ask their LLM tool:
> *"What's blocked on the Auth Service right now?"*
> *"What decisions were made on Payments this week?"*
> *"Catch me up on Project X"*

Counterpart answers via an MCP server that any LLM tool (Claude Code, GitHub Copilot) can query.

---

## How it works

```
GitHub/Gitlab (commits + PRs)    ──┐
                                   ├──► LLM Judge (relevance + classify) ──► Notion Page/Confluence/Any shared Space
Gmail/Outlook (subject + snippet) ─┘                                              │
                                                                           │
Claude Code / Copilot ◄── MCP Server ◄────────────────────────────────────┘
```

Each project gets a structured Notion page:

| Section | What's in it |
|---------|-------------|
| 🚨 Blockers | Anything blocking progress |
| 🔄 Business — In Progress | Active business decisions, negotiations |
| ✅ Business — Done | Finalised business items |
| 🔄 Engineering — In Progress | Active dev work, open PRs |
| ✅ Engineering — Done | Merged PRs, completed work |
| 🚫 Blocked | Engineering work blocked on something |
| 📋 Activity Feed | Everything else |

---

## Quickstart

### 1. Clone and install

```bash
git clone https://github.com/YuvrajSinghl/counterpart
pip install -r requirements.txt
```

### 2. Configure

```bash
cp counterpart.example.yaml counterpart.yaml
```

Edit `counterpart.yaml`:

```yaml
llm:
  base_url: "https://api.openai.com/v1"   # or Anthropic, Ollama, etc.
  api_key: "sk-..."
  model: "gpt-4o"                          # or claude-3-5-sonnet-20241022

github:
  token: "ghp_..."                         # read:repo scope only

gmail:
  credentials_file: "gmail_credentials.json"
  token_file: "gmail_token.json"
  initial_lookback_days: 7   # days to import on first setup; subsequent runs use the schedule interval

notion:
  api_key: "secret_..."
  parent_page_id: "..."                    # Notion page where projects will be created

Notes:
- The first Gmail run imports the last `initial_lookback_days` worth of emails.
- Subsequent scheduled runs use `schedule.interval_hours` to search only recent email.
- To force the initial import again, delete `gmail_token.json.initial_import_done` and rerun.

projects:
  - id: "auth-service"
    name: "Auth Service"
    description: "JWT authentication and session management"
    github_repos:
      - "myorg/auth-service"
    gmail_keywords:
      - "auth service"
      - "JWT"
```

### 3. Set up Gmail OAuth

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Enable the Gmail API
3. Create OAuth2 credentials → Desktop App → download as `gmail_credentials.json`
4. On first run, a browser window opens to authorise — token saved automatically

### 4. Run ingestion once

```bash
python -m counterpart.main --once
```

### 5. Run on schedule (every 6 hours)

```bash
python -m counterpart.main
```

Or via cron:
```
0 */6 * * * cd /path/to/counterpart && python -m counterpart.main --once >> logs/counterpart.log 2>&1
```

---

## Querying via MCP

### Claude Code

Add to your `~/.claude/mcp_config.json` (or `.claude/mcp_config.json` in your project):

```json
{
  "mcpServers": {
    "counterpart": {
      "command": "python",
      "args": ["-m", "counterpart.mcp.server"],
      "cwd": "/path/to/counterpart"
    }
  }
}
```

### GitHub Copilot

Add to your MCP settings:
```json
{
  "servers": {
    "counterpart": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "counterpart.mcp.server", "--config", "/path/to/counterpart.yaml"]
    }
  }
}
```

### Available MCP tools

| Tool | What it does |
|------|-------------|
| `list_projects` | List all tracked projects |
| `get_project_status` | Full structured status of a project |
| `get_blockers` | Current blockers only |
| `get_in_progress` | What is actively being worked on |
| `get_decisions` | All business and engineering decisions |
| `search_project` | Full-text search across project memory |

### Example queries

```
"What's blocking the auth service?"
→ calls get_blockers("auth-service")

"Catch me up on payments this week"
→ calls get_project_status("payments")

"What was decided about the database migration?"
→ calls search_project("auth-service", "database migration")

"What's in progress across all projects?"
→ calls list_projects(), then get_in_progress() for each
```

---

## Privacy

- **No chat scraping.** Slack, Teams — not touched.
- **Gmail: subject + 500-char snippet only.** Never stored or logged. Used only to judge relevance.
- **Your credentials stay local.** Nothing flows through Counterpart servers — it's all direct: GitHub API → LLM (your key) → your Notion.
- **Open source.** Read the code. Run it yourself.

---

## Project structure

```
counterpart/
├── core/
│   ├── models.py          # Signal, ProjectConfig, ContextType, StatusType
│   ├── config.py          # YAML loader with env var overrides
│   ├── llm_judge.py       # OpenAI-compatible relevance classifier
│   └── ingestion.py       # Orchestrator — scrape → judge → write
├── scrapers/
│   ├── github_scraper.py  # GitHub cloud API — commits + PRs
│   └── gmail_scraper.py   # Gmail OAuth2 — subject + snippet only
├── notion/
│   ├── writer.py          # Creates + updates structured Notion pages
│   └── reader.py          # Reads Notion pages for MCP queries
├── mcp/
│   └── server.py          # Platform-agnostic MCP server (6 tools)
└── main.py                # Entry point + APScheduler
tests/
├── test_core.py           # 23 tests — models, config, judge, scrapers
└── test_mcp.py            # 19 tests — formatters, notion reader
counterpart.example.yaml   # Config template
requirements.txt
```

---

## Running tests

```bash
python -m pytest tests/ -v
# 42 tests, all passing
```

---

## Environment variable overrides

All sensitive values can be set via env vars instead of the YAML file:

| Variable | Overrides |
|----------|-----------|
| `COUNTERPART_LLM_API_KEY` | `llm.api_key` |
| `COUNTERPART_LLM_BASE_URL` | `llm.base_url` |
| `COUNTERPART_LLM_MODEL` | `llm.model` |
| `COUNTERPART_GITHUB_TOKEN` | `github.token` |
| `COUNTERPART_NOTION_API_KEY` | `notion.api_key` |

---

## Roadmap

- [ ] JIRA integration (enterprise / Atlassian)
- [ ] Office 365 / Outlook email support
- [ ] GitHub Issues scraping
- [ ] Web UI for project setup (for non-technical users)
- [ ] Multi-user access management
