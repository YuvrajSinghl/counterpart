"""
counterpart/core/ingestion.py

Orchestrates a full ingestion run for all projects:
  1. Scrape GitHub and Gmail
  2. Judge relevance + classify via LLM
  3. Write to Notion
"""
import logging
from datetime import datetime, timezone

from counterpart.core.config import AppConfig
from counterpart.core.llm_judge import LLMJudge
from counterpart.core.models import ProjectConfig
from counterpart.notion.writer import NotionWriter
from counterpart.scrapers.github_scraper import GitHubScraper
from counterpart.scrapers.gmail_scraper import GmailScraper

logger = logging.getLogger(__name__)


class IngestionEngine:
    def __init__(self, config: AppConfig):
        self.config = config
        self.github = GitHubScraper(
            token=config.github_token,
            lookback_hours=config.schedule_interval_hours,
        )
        self.gmail = GmailScraper(
            credentials_file=config.gmail_credentials_file,
            token_file=config.gmail_token_file,
            lookback_hours=config.schedule_interval_hours,
            initial_lookback_days=config.gmail_initial_lookback_days,
        )
        self.judge = LLMJudge(config.llm)
        self.notion = NotionWriter(
            api_key=config.notion_api_key,
            parent_page_id=config.notion_parent_page_id,
        )

    def run(self) -> dict[str, int]:
        """
        Full ingestion cycle across all projects.
        Returns {project_id: entries_written}.
        """
        started = datetime.now(tz=timezone.utc)
        logger.info("=== Counterpart ingestion started at %s ===", started.isoformat())

        results = {}
        for project in self.config.projects:
            try:
                written = self._run_project(project)
                results[project.id] = written
            except Exception as e:
                logger.error("Ingestion failed for project '%s': %s", project.id, e)
                results[project.id] = 0

        elapsed = (datetime.now(tz=timezone.utc) - started).total_seconds()
        total = sum(results.values())
        logger.info(
            "=== Ingestion complete in %.1fs — %d entries written across %d projects ===",
            elapsed, total, len(self.config.projects),
        )
        return results

    def _run_project(self, project: ProjectConfig) -> int:
        logger.info("--- Project: %s ---", project.name)

        # 1. Scrape
        raw_signals = []

        github_signals = self.github.scrape_many(project.github_repos, project.id)
        logger.info("  GitHub: %d raw signals", len(github_signals))
        raw_signals.extend(github_signals)

        gmail_signals = self.gmail.scrape(project.gmail_keywords, project.id)
        logger.info("  Gmail:  %d raw signals", len(gmail_signals))
        raw_signals.extend(gmail_signals)

        if not raw_signals:
            logger.info("  No signals found — skipping")
            return 0

        # 2. Judge + classify via LLM
        relevant = self.judge.judge_many(raw_signals, project)
        logger.info("  LLM judge: %d/%d relevant", len(relevant), len(raw_signals))

        if not relevant:
            return 0

        # 3. Write to Notion
        written = self.notion.write_signals(project, relevant)
        return written
