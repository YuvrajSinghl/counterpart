"""
counterpart/core/config.py
Loads counterpart.yaml into typed AppConfig.
"""
import os
from pathlib import Path

import yaml

from counterpart.core.models import AppConfig, LLMConfig, ProjectConfig


def load_config(path: str = "counterpart.yaml") -> AppConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}\n"
            f"Copy counterpart.example.yaml to counterpart.yaml and fill in your credentials."
        )

    with open(config_path) as f:
        raw = yaml.safe_load(f)

    # Allow env var overrides for sensitive values
    llm_raw = raw.get("llm", {})
    github_raw = raw.get("github", {})
    gmail_raw = raw.get("gmail", {})
    notion_raw = raw.get("notion", {})

    llm = LLMConfig(
        base_url=os.getenv("COUNTERPART_LLM_BASE_URL", llm_raw.get("base_url", "https://api.openai.com/v1")),
        api_key=os.getenv("COUNTERPART_LLM_API_KEY", llm_raw.get("api_key", "")),
        model=os.getenv("COUNTERPART_LLM_MODEL", llm_raw.get("model", "gpt-4o")),
    )

    projects = [
        ProjectConfig(
            id=p["id"],
            name=p["name"],
            description=p.get("description", ""),
            github_repos=p.get("github_repos", []),
            gmail_keywords=[kw.lower() for kw in p.get("gmail_keywords", [])],
            notion_page_id=p.get("notion_page_id", ""),
        )
        for p in raw.get("projects", [])
    ]

    return AppConfig(
        llm=llm,
        github_token=os.getenv("COUNTERPART_GITHUB_TOKEN", github_raw.get("token", "")),
        gmail_credentials_file=gmail_raw.get("credentials_file", "gmail_credentials.json"),
        gmail_token_file=gmail_raw.get("token_file", "gmail_token.json"),
        gmail_initial_lookback_days=gmail_raw.get("initial_lookback_days", 7),
        notion_api_key=os.getenv("COUNTERPART_NOTION_API_KEY", notion_raw.get("api_key", "")),
        notion_parent_page_id=notion_raw.get("parent_page_id", ""),
        schedule_interval_hours=raw.get("schedule", {}).get("interval_hours", 6),
        projects=projects,
    )
