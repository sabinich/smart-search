"""Reviewed customer terminology attached to a specific feed leaf or attribute value."""

from functools import lru_cache
import json
from pathlib import Path

from .normalize import text_key


@lru_cache(maxsize=1)
def reviewed_vocabulary():
    raw = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    features = {
        (text_key(field), text_key(value)): tuple(map(text_key, phrases))
        for field, values in raw["attributes"].items()
        for value, phrases in values.items()
    }
    return raw["categories"], features
