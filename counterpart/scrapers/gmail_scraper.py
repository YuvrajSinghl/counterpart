"""
counterpart/scrapers/gmail_scraper.py

Scrapes Gmail via Google API (OAuth2).
Reads subject + body snippet only — no full email bodies stored.
Filters by project keywords before sending anything to the LLM judge.

Setup:
  1. Go to Google Cloud Console → APIs → Gmail API → Enable
  2. Create OAuth2 credentials (Desktop app) → download as gmail_credentials.json
  3. On first run, a browser window opens for you to authorize
  4. Token is saved to gmail_token.json for subsequent runs
"""
import base64
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from counterpart.core.models import Signal, SignalType

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
SNIPPET_MAX = 500   # chars of body snippet to pass to LLM judge


class GmailScraper:
    def __init__(
        self,
        credentials_file: str,
        token_file: str,
        lookback_hours: int = 6,
        initial_lookback_days: int = 7,
    ):
        self.credentials_file = credentials_file
        self.token_file = token_file
        self.lookback_hours = lookback_hours
        self.initial_lookback_days = initial_lookback_days
        self._initial_import_marker = Path(f"{token_file}.initial_import_done")
        self._service = None

    def is_configured(self) -> bool:
        return Path(self.credentials_file).exists()

    def scrape(self, keywords: list[str], project_id: str) -> list[Signal]:
        """
        Search Gmail for messages matching any keyword, return raw signals.
        Relevance judgement happens later in the LLM judge.
        """
        if not self.is_configured():
            logger.warning(
                "Gmail not configured — %s not found. Skipping.", self.credentials_file
            )
            return []

        try:
            service = self._get_service()
        except Exception as e:
            logger.error("Gmail auth failed: %s", e)
            return []

        signals = []
        use_initial_lookback = not self._initial_import_marker.exists()
        lookback_hours = (
            self.initial_lookback_days * 24 if use_initial_lookback else self.lookback_hours
        )
        since_dt = datetime.now(tz=timezone.utc) - timedelta(hours=lookback_hours)
        after_epoch = int(since_dt.timestamp())

        if use_initial_lookback:
            logger.info(
                "Gmail first import: using %d days lookback",
                self.initial_lookback_days,
            )

        for keyword in keywords:
            query = f'"{keyword}" after:{after_epoch}'
            try:
                msgs = self._search(service, query)
                for msg in msgs[:20]:   # cap per keyword
                    sig = self._message_to_signal(service, msg["id"], project_id)
                    if sig:
                        signals.append(sig)
            except Exception as e:
                logger.error("Gmail search failed for keyword '%s': %s", keyword, e)

        # Deduplicate by message id
        seen = set()
        unique = []
        for s in signals:
            if s.url not in seen:
                seen.add(s.url)
                unique.append(s)

        if use_initial_lookback:
            self._mark_initial_import_done()

        logger.info("Gmail: %d signals for project %s", len(unique), project_id)
        return unique

    # ── internal ──────────────────────────────────────────────────────────

    def _get_service(self):
        if self._service:
            return self._service

        creds = None
        if Path(self.token_file).exists():
            creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    self.credentials_file, SCOPES
                )
                creds = flow.run_local_server(port=0)
            with open(self.token_file, "w") as f:
                f.write(creds.to_json())

        self._service = build("gmail", "v1", credentials=creds)
        return self._service

    def _mark_initial_import_done(self):
        try:
            self._initial_import_marker.write_text("done")
        except Exception:
            logger.debug("Could not write Gmail initial import marker file")

    def _search(self, service, query: str) -> list[dict]:
        result = service.users().messages().list(
            userId="me", q=query, maxResults=20
        ).execute()
        return result.get("messages", [])

    def _message_to_signal(self, service, msg_id: str, project_id: str) -> Optional[Signal]:
        try:
            msg = service.users().messages().get(
                userId="me",
                id=msg_id,
                format="metadata",
                metadataHeaders=["Subject", "From", "Date"],
            ).execute()

            headers = {
                h["name"]: h["value"]
                for h in msg.get("payload", {}).get("headers", [])
            }

            subject = headers.get("Subject", "(no subject)").strip()
            sender = headers.get("From", "").strip()
            date_str = headers.get("Date", "")
            snippet = msg.get("snippet", "")[:SNIPPET_MAX]

            ts = self._parse_date(date_str)

            # Pass both subject and snippet so LLM judge has enough context
            summary = f"Subject: {subject}\nSnippet: {snippet}"

            return Signal(
                type=SignalType.EMAIL_UPDATE,   # LLM judge will refine this
                source="gmail",
                project_id=project_id,
                timestamp=ts,
                summary=summary,
                raw_title=subject,
                author=sender,
                url=f"gmail:{msg_id}",          # reference only, not a real URL
            )
        except Exception as e:
            logger.debug("Could not parse Gmail message %s: %s", msg_id, e)
            return None

    @staticmethod
    def _parse_date(date_str: str) -> datetime:
        from email.utils import parsedate_to_datetime
        try:
            return parsedate_to_datetime(date_str).astimezone(timezone.utc)
        except Exception:
            return datetime.now(tz=timezone.utc)
