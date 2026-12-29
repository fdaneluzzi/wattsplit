"""Every language has the same texts, with the same placeholders, as English."""

import json
import re
from pathlib import Path

import pytest

FOLDER = Path(__file__).parent.parent / "custom_components" / "wattsplit" / "translations"
LANGUAGES = sorted(p.stem for p in FOLDER.glob("*.json") if p.stem != "en")


def texts(language):
    """Dotted key -> text."""

    def walk(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                yield from walk(value, f"{path}.{key}" if path else key)
        else:
            yield path, node

    return dict(walk(json.loads((FOLDER / f"{language}.json").read_text("utf-8")), ""))


def placeholders(text):
    return set(re.findall(r"\{\w+\}", text))


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_keys_as_english(language):
    english, other = texts("en").keys(), texts(language).keys()
    assert not english - other, "missing"
    assert not other - english, "not in en.json"


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_placeholders_as_english(language):
    other = texts(language)
    wrong = [k for k, text in texts("en").items() if k in other and placeholders(other[k]) != placeholders(text)]
    assert not wrong
