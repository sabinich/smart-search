"""Resolve a desktop application's target OS without guessing from an exclusion."""

import re
from dataclasses import dataclass

from .normalize import text_key


_NAMES = {"линукс": "linux", "linux": "linux", "виндовс": "windows", "виндоус": "windows",
          "windows": "windows", "macos": "macos", "макос": "macos"}
_LABEL = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}
_OS = r"(?:" + "|".join(_NAMES) + r")"
_NEGATED = re.compile(r"\b(?:не\s+(?:(?:на|для|под)\s+)?|кроме\s+|за\s+исключением\s+)(" + _OS + r")\b")
_NAMED = re.compile(r"\b(" + _OS + r")\b")
_APP = re.compile(r"\b(?:программ\w*|приложени\w*|ассистент\w*|редактор\w*|антивирус\w*|браузер\w*|софт|утилит\w*)\b")
_EQUIPMENT = re.compile(r"\b(?:ноутбук\w*|монитор\w*|принтер\w*|видеокарт\w*|системн\w* блок\w*)\b")


@dataclass(frozen=True)
class PlatformChoice:
    query: str
    platforms: tuple[str, ...]
    question: str | None = None
    choices: tuple[str, ...] = ()
    conflict: bool = False


def desktop_platform(query, answer, filters):
    source = text_key(query)
    detail = text_key(answer or "")
    if not _APP.search(source) or _EQUIPMENT.search(source) or filters.get("kind") == "hardware":
        return None
    excluded = {_NAMES[v] for v in _NEGATED.findall(source + " " + detail)}
    if not excluded:
        return None
    base, detail = (_NEGATED.sub(" ", value) for value in (source, detail))
    host = filters.get("platform")
    allowed = set([host] if isinstance(host, str) else host if host is not None else _LABEL)
    allowed.difference_update(excluded)
    named = {_NAMES[v] for v in _NAMED.findall(base + " " + detail)}
    if not allowed or named - allowed:
        return PlatformChoice("", (), "Указанные условия по операционной системе противоречат друг другу. Какое условие изменить?", conflict=True)
    if not named and not host:
        choices = tuple(label for key, label in _LABEL.items() if key in allowed)
        return PlatformChoice("", (), "На какой операционной системе будет работать программа?", choices)
    # Keep product names and all non-platform conditions for the next lookup.
    # Positive requirements are enforced by the existing SKU-level platform filter.
    cleaned = re.sub(r"\(\s*\)", " ", base)
    if detail.strip(" .,;()") and not _NAMED.fullmatch(detail.strip(" .,;()")):
        cleaned += " " + detail
    return PlatformChoice(" ".join(cleaned.split()), tuple(sorted(named or allowed)))
