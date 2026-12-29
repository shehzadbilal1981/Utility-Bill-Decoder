"""Draft a customer reply from an answer. The model may word it; code guarantees no figure is invented."""
from __future__ import annotations

import logging
import re

from .llm import LLMError
from .prompts import REPLY_SYSTEM, REPLY_USER

log = logging.getLogger(__name__)
LANGUAGES = ("English", "Urdu")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


def template_reply(answer: str) -> str:
    return (f"Dear Customer,\n\nThank you for contacting us about your electricity bill.\n\n{answer.strip()}\n\n"
            f"If anything is unclear, please reply to this message and we will be happy to help.\n\n"
            f"Kind regards,\nBill Helpdesk")


def draft_reply(question: str, answer: str, client=None, language: str = "English") -> tuple[str, str]:
    """Return (message, note). Falls back to a fixed template whenever the model's draft can't be trusted."""
    if client is None:
        note = "Standard wording (no model connection)."
        if language != "English":
            note = f"{language} needs a model connection, so this is the standard English wording."
        return template_reply(answer), note
    try:
        text = client.complete(REPLY_SYSTEM.format(language=language),
                               REPLY_USER.format(question=question, answer=answer))
    except LLMError as exc:
        return template_reply(answer), f"Standard wording, because the model call failed: {exc}"
    invented = _numbers(text) - _numbers(answer) - _numbers(question)
    if invented:
        log.warning("Reply draft contained figures that are not in the answer: %s", sorted(invented))
        return template_reply(answer), "Standard wording: the model's draft had figures that aren't in the answer."
    return text, f"Drafted by the model in {language}; every figure was checked against the answer."
