from __future__ import annotations

import pytest

from smos.ingest.segmenter import _split_sentences


def _sentences(text: str) -> list[str]:
    return [text[s:e] for s, e in _split_sentences(text)]


@pytest.mark.parametrize("text, first_ends_with", [
    ("Use a fixture, e. g. a clamp. Next sentence follows.", "clamp. "),
    ("Verwenden Sie z. B. eine Klemme. Danach folgt der Test.", "Klemme. "),
    ("That is, i. e. the load. Done.", "load. "),
    ("Use a fixture, e.g. a clamp. Next sentence follows.", "clamp. "),
    ("Torque of approx. 5 Nm applies. Next.", "applies. "),
    ("Siehe Abs. 3 und bzw. Anhang B. Weiter.", "B. "),
    ("See Annex A. The next sentence.", "A. "),
    ("First sentence. Second sentence.", "sentence. "),
])
def test_two_sentences(text: str, first_ends_with: str) -> None:
    parts = _sentences(text)
    assert len(parts) == 2, parts
    assert parts[0].endswith(first_ends_with)
    assert "".join(parts) == text


def test_other_terminators_still_split() -> None:
    assert len(_sentences("Is it so? Yes! Fine.")) == 3


def test_abbreviation_mid_sentence_is_kept_whole() -> None:
    text = "A load, e. g. 5 N, applies."
    assert _sentences(text) == [text]
