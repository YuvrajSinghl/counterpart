"""
counterpart/core/llm_judge.py

Uses any OpenAI-compatible LLM to:
  1. Decide if a signal is relevant to a project
  2. Classify it into context type (business / engineering / blocker)
  3. Classify its status (done / in_progress / blocked)
  4. Rewrite the summary into a clean 1-line human-readable entry

Works with OpenAI, Anthropic, Ollama, or any OpenAI-compatible endpoint.
"""
import json
import logging
import re
from typing import Optional

from openai import OpenAI

from counterpart.core.models import ContextType, LLMConfig, ProjectConfig, Signal, SignalType, StatusType

logger = logging.getLogger(__name__)

_JUDGE_PROMPT = """You are a project signal classifier for a project memory system.

Project: {project_name}
Description: {project_description}

Signal source: {source}
Signal type: {signal_type}
Raw content:
{summary}

Your job:
1. Decide if this signal is RELEVANT to the project above.
   - For GitHub signals: almost always relevant if it comes from the project's repo.
   - For Gmail signals: relevant only if the email clearly discusses this specific project's work, decisions, or blockers. Ignore generic company emails, HR, newsletters.

2. If relevant, classify:
   - context_type: "business" (decisions, priorities, stakeholder updates)
   - context_type: "engineering" (code, architecture, technical)
   - context_type: "blocker" (something blocking progress)
   - status: "done" (completed work)
   - status: "in_progress" (ongoing work)
   - status: "blocked" (waiting on something)
   - summary: rewrite as a clean single sentence (max 120 chars) that captures the key information. No jargon. Start with a verb.

Respond ONLY with valid JSON, no markdown, no explanation.
Example:
{{"relevant": true, "context_type": "business", "status": "in_progress", "summary": "Review the email and follow up with the product team."}}
"""


class LLMJudge:
    def __init__(self, config: LLMConfig):
        self.config = config
        self.client = OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
        )

    def judge(self, signal: Signal, project: ProjectConfig) -> Signal:
        """
        Enrich a signal with relevance, context_type, status, and clean summary.
        Returns the signal mutated in place.
        """
        prompt = _JUDGE_PROMPT.format(
            project_name=project.name,
            project_description=project.description,
            source=signal.source,
            signal_type=signal.type.value,
            summary=signal.summary[:1000],  # cap context sent to LLM
        )

        try:
            response = self.client.chat.completions.create(
                model=self.config.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=200,
            )
            raw = response.choices[0].message.content.strip()

            try:
                result = json.loads(raw)
            except json.JSONDecodeError:
                extracted = re.search(r"\{.*\}", raw, re.S)
                if extracted:
                    raw = extracted.group(0)
                    result = json.loads(raw)
                else:
                    raise

            signal.relevant = result.get("relevant", False)

            if signal.relevant:
                ct = result.get("context_type")
                st = result.get("status")
                sm = result.get("summary")

                signal.context_type = ContextType(ct) if ct in ContextType._value2member_map_ else None
                signal.status = StatusType(st) if st in StatusType._value2member_map_ else None
                if sm:
                    signal.summary = sm

        except json.JSONDecodeError as e:
            logger.warning(
                "LLM returned invalid JSON for signal '%s'. raw response: %s",
                signal.raw_title,
                raw[:1000] if isinstance(raw, str) else str(raw),
            )
            signal.relevant = False
        except Exception as e:
            logger.error("LLM judge failed for signal '%s': %s", signal.raw_title, e)
            signal.relevant = False

        return signal

    def judge_many(self, signals: list[Signal], project: ProjectConfig) -> list[Signal]:
        """Judge all signals, return only relevant ones."""
        results = []
        for signal in signals:
            enriched = self.judge(signal, project)
            if enriched.relevant:
                results.append(enriched)

        logger.info(
            "LLM judge: %d/%d signals relevant for project '%s'",
            len(results), len(signals), project.id,
        )
        return results
