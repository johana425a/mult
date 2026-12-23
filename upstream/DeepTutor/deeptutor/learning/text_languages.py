"""Whether the words of two texts can be compared: only when both can be in one language.

A lesson is checked against the passages it was taught from by the words that both have.
Between two languages that says nothing, however closely the lesson follows the passage.

The letters tell most languages apart. Chinese and Japanese share theirs: there the kana
decide, and in a term without any, the characters that only one of the two writes. Languages
with the same alphabet are told apart by their little words, once a text has enough of them.
"""

from __future__ import annotations

from collections import Counter
import re

#: A text is written in a script when it has one word of it for ten of another.
_SCRIPT_SHARE = 10
#: Japanese has more kana than Chinese characters, and full of technical terms still one for two.
_KANA_SHARE = 3
#: So many characters with hardly any kana are Chinese; fewer may be a term of either.
_A_SENTENCE = 20
#: So many little words tell the language of a text, when no other has half as many.
_ENOUGH_LITTLE_WORDS = 5
_SAMPLES = 20
_SAMPLE_CHARS = 1_000

_HAN = re.compile(r"[\u3400-\u9fff]")
_KANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_HANGUL = re.compile(r"[\uac00-\ud7a3]")
_CYRILLIC_WORD = re.compile(r"[\u0400-\u04ff]{5,}")
_LATIN_WORD = re.compile(r"[^\W\d_]{5,}", re.ASCII)
_WORD = re.compile(r"[^\W\d_]+")

_LITTLE_WORDS = {
    "latin": {
        "en": "the of and is are that with this from by",
        "fr": "les des et est dans une pour qui sur du",
        "de": "der die das und ist nicht mit ein eine von",
        "es": "los las del el una es por con para como",
        "pt": "os as do da uma não com em são ao",
        "it": "il di che è una per sono della nel gli",
    },
    "cyrillic": {
        "ru": "и в не на что это как из при или",
        "uk": "і в не на що це як із при або",
    },
}


def comparable(words: str, text: str) -> bool:
    """Whether *words* could stand in *text*: a Chinese term never does in an English book."""
    step = max(_SAMPLE_CHARS, len(text) // _SAMPLES)
    sample = "".join(text[at : at + _SAMPLE_CHARS] for at in range(0, len(text), step))
    own, there = _languages(words), _languages(sample)
    # A text is in the first of its languages; the next ones are those of its terms.
    return not own or not there or not own[0].isdisjoint(set().union(*there))


def _languages(text: str) -> list[set[str]]:
    """For each script that *text* is written in: the languages it can be. Latin comes last."""
    han, kana = "".join(_HAN.findall(text)), len(_KANA.findall(text))
    amounts = {
        "han": len(han) + kana,
        "hangul": len(_HANGUL.findall(text)),
        "cyrillic": len(_CYRILLIC_WORD.findall(text)),
        "latin": len(_LATIN_WORD.findall(text)),
    }
    most = max(amounts.values())
    found = []
    for script, amount in amounts.items():
        # One character is a sign beside a formula, not a language.
        if amount <= (script in {"han", "hangul"}) or amount * _SCRIPT_SHARE < most:
            continue
        if script == "han":
            found.append(_chinese_or_japanese(han, kana))
        elif script == "hangul":
            found.append({"ko"})
        else:
            found.append(_by_little_words(text, _LITTLE_WORDS[script]))
    return found


def _chinese_or_japanese(han: str, kana: int) -> set[str]:
    if kana * _KANA_SHARE >= len(han):
        return {"ja"}
    japanese = _is_written_with(han, "shift_jis")
    chinese = _is_written_with(han, "gb2312") or _is_written_with(han, "big5")
    if japanese and (not chinese or kana and len(han) < _A_SENTENCE):
        return {"ja"}
    return {"zh"} if len(han) >= _A_SENTENCE or chinese and not japanese else {"zh", "ja"}


def _is_written_with(characters: str, standard: str) -> bool:
    """Whether all of them are in the character set that a country made for its own language."""
    try:
        characters.encode(standard)
    except UnicodeEncodeError:
        return False
    return True


def _by_little_words(text: str, languages: dict[str, str]) -> set[str]:
    count = Counter(_WORD.findall(text.casefold()))
    hits = {name: sum(count[word] for word in little.split()) for name, little in languages.items()}
    first, second = sorted(hits, key=lambda name: -hits[name])[:2]
    if hits[first] >= _ENOUGH_LITTLE_WORDS and hits[first] >= 2 * hits[second]:
        return {first}
    return set(languages)


__all__ = ["comparable"]
