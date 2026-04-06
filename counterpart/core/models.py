"""
counterpart/core/models.py
All shared data structures.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class SignalType(str, Enum):
    # GitHub
    COMMIT = "commit"
    PR_OPENED = "pr_opened"
    PR_MERGED = "pr_merged"
    PR_CLOSED = "pr_closed"
    # Gmail
    EMAIL_DECISION = "email_decision"
    EMAIL_BLOCKER = "email_blocker"
    EMAIL_UPDATE = "email_update"


class ContextType(str, Enum):
    BUSINESS = "business"
    ENGINEERING = "engineering"
    BLOCKER = "blocker"


class StatusType(str, Enum):
    DONE = "done"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"


@dataclass
class Signal:
    """A single scraped and classified signal."""
    type: SignalType
    source: str                        # "github" | "gmail"
    project_id: str
    timestamp: datetime
    summary: str                       # 1-line summary written by LLM judge
    context_type: Optional[ContextType] = None
    status: Optional[StatusType] = None
    author: Optional[str] = None
    url: Optional[str] = None         # PR url, commit url
    raw_title: Optional[str] = None   # original title before LLM processing
    relevant: bool = True


@dataclass
class ProjectConfig:
    id: str
    name: str
    description: str
    github_repos: list[str]
    gmail_keywords: list[str]
    notion_page_id: str = ""          # filled after first run


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str


@dataclass
class AppConfig:
    llm: LLMConfig
    github_token: str
    gmail_credentials_file: str
    gmail_token_file: str
    gmail_initial_lookback_days: int
    notion_api_key: str
    notion_parent_page_id: str
    schedule_interval_hours: int
    projects: list[ProjectConfig]
