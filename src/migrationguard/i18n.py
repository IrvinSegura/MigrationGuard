"""Messages in English and Spanish.

Findings and probe reports carry both languages: the terminal, JSON, SARIF and GitHub outputs
use English, and the HTML report of ``probe`` holds both and lets the reader switch, with
Spanish selected first. Writing both versions next to each other, where the message is built,
keeps them in sync, and the type checker rejects a message with only one of them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Language(StrEnum):
    ES = "es"
    EN = "en"


# The language a bilingual report shows first.
DEFAULT_LANGUAGE = Language.ES


@dataclass(frozen=True, slots=True)
class Text:
    """One message in every supported language."""

    en: str
    es: str

    def get(self, language: Language) -> str:
        return self.es if language is Language.ES else self.en

    def __add__(self, other: object) -> Text:
        if not isinstance(other, Text):
            return NotImplemented
        return Text(en=self.en + other.en, es=self.es + other.es)


def join(parts: Iterable[Text], separator: str) -> Text:
    """``separator.join`` over each language."""
    items = list(parts)
    return Text(
        en=separator.join(p.en for p in items),
        es=separator.join(p.es for p in items),
    )
