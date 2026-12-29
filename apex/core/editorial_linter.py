from __future__ import annotations

import re

from apex.core.schema import ChannelConfig


_STAGE_DIRECTIONS = re.compile(r"\[(?:PAUSE|CLIMAX\s+SILENCE|SFX\s*:[^\]]*|[A-Z][A-Z0-9 _-]{1,40})\]", re.I)
_NUMBER_WORDS = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
    6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven",
    12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen",
}
_TENS = {20: "twenty", 30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety"}


def _under_thousand(value: int) -> str:
    if value < 20:
        return _NUMBER_WORDS[value]
    if value < 100:
        tens, unit = divmod(value, 10)
        return _TENS[tens * 10] + (f" {_NUMBER_WORDS[unit]}" if unit else "")
    hundreds, rest = divmod(value, 100)
    return _NUMBER_WORDS[hundreds] + " hundred" + (f" {_under_thousand(rest)}" if rest else "")


def _integer_words(value: int) -> str:
    if value < 1000:
        return _under_thousand(value)
    for scale, label in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (10**3, "thousand")):
        if value >= scale:
            whole, remainder = divmod(value, scale)
            result = f"{_integer_words(whole)} {label}"
            return result + (f" {_integer_words(remainder)}" if remainder else "")
    raise ValueError("integer value outside supported range")


def _decimal_words(value: str) -> str:
    whole, fraction = value.split(".", 1)
    fractional = " ".join(_NUMBER_WORDS[int(char)] for char in fraction)
    return f"{_integer_words(int(whole))} point {fractional}"


def _year_words(year: int) -> str:
    if 1900 <= year <= 1999:
        century, remainder = divmod(year, 100)
        return _integer_words(century) + (" hundred" if remainder == 0 else f" {_under_thousand(remainder)}")
    if year == 2000:
        return "two thousand"
    if 2001 <= year <= 2009:
        return "two thousand " + _under_thousand(year - 2000)
    if 2010 <= year <= 2099:
        first, last = divmod(year, 100)
        return _under_thousand(first) + " " + (_under_thousand(last) if last else "hundred")
    return _integer_words(year)


def _expand_english_numbers(text: str) -> str:
    currency = re.compile(r"\$(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>[TBMK])?\b", re.I)

    def currency_repl(match: re.Match[str]) -> str:
        raw = match.group("num").replace(",", "")
        scale = (match.group("scale") or "").upper()
        amount = _decimal_words(raw) if "." in raw else _integer_words(int(raw))
        label = {"T": "trillion", "B": "billion", "M": "million", "K": "thousand"}.get(scale)
        if label:
            return f"{amount} {label} dollars"
        return f"{amount} dollars"

    text = currency.sub(currency_repl, text)

    def percent_repl(match: re.Match[str]) -> str:
        raw = match.group(1).replace(",", "")
        return f"{_decimal_words(raw) if '.' in raw else _integer_words(int(raw))} percent"

    text = re.sub(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*%", percent_repl, text)

    def year_repl(match: re.Match[str]) -> str:
        year = int(match.group(0))
        return _year_words(year) if 1900 <= year <= 2099 else match.group(0)

    return re.sub(r"\b(?:19\d{2}|20\d{2})\b", year_repl, text)


def normalize_for_tts(text: str, lang: str = "en") -> str:
    """Remove editorial markup and normalize narration for speech synthesis."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    cleaned = _STAGE_DIRECTIONS.sub(" ", text)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"\*\*|__|~~|\x60{1,3}", "", cleaned)
    cleaned = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", cleaned)
    cleaned = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if lang.lower().split("-")[0] == "en":
        cleaned = _expand_english_numbers(cleaned)
    return cleaned


_INSIDER_PATTERNS = (
    (re.compile(r"\bi\s+personally\s+witnessed\b", re.I), "unverifiable first-hand claim: 'I personally witnessed'"),
    (re.compile(r"\bas\s+a\s+former\s+(?:banker|insider|advisor)\b", re.I), "unverifiable insider credential claim"),
    (re.compile(r"\bi\s+worked\s+at\s+a\s+family\s+office\b", re.I), "unverifiable first-hand employment claim"),
)
_LEGAL_TERMS = re.compile(r"\b(?:criminal|fraudster|thief|guilty|illegal|criminally\s+liable)\b", re.I)
_LEGAL_ATTRIBUTION = re.compile(r"\b(?:allegedly|reportedly|according\s+to|court\s+records|filing|report)\b", re.I)


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w’'-]+\b", text, flags=re.UNICODE))


def lint_script(script_text: str, config: ChannelConfig, *, skip_length_check: bool = False) -> list[str]:
    """Return deterministic, actionable editorial failures; an empty list is a pass."""
    failures: list[str] = []
    script = (script_text or "").strip()
    if not script:
        return ["Script is empty; provide a complete narration draft."]

    words = _word_count(script)
    if not skip_length_check:
        minimum = int(config.target_duration_minutes * 115)
        maximum = int(config.target_duration_minutes * 195)
        if words < minimum or words > maximum:
            failures.append(f"Word count {words} is outside the {minimum}-{maximum} word range for {config.target_duration_minutes:g} minutes.")

    lowered = script.casefold()
    for cliche in config.banned_cliches:
        phrase = str(cliche).strip()
        if phrase and phrase.casefold() in lowered:
            failures.append(f"Banned cliché detected: {phrase!r}.")

    opening = " ".join(re.findall(r"\b[\w’'-]+\b", script)[:65]).casefold()
    if not (re.search(r"\b(?:19\d{2}|20\d{2})\b", opening) or re.search(r"\b(?:nineteen|nineteen\s+hundred|two thousand|twenty\s+(?:ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety))\b", opening)):
        failures.append("Opening Hook: the first 65 words must contain a specific year (numeric or spelled out).")
    if not re.search(r"\b\d+(?:[.,]\d+)?\b|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|billion|trillion)\b", opening):
        failures.append("Opening Hook: the first 65 words must contain a concrete number or figure.")
    if not re.search(r"\b(?:but|yet|still|zero|never|instead|how|secret|loophole|legally|hidden)\b", opening):
        failures.append("Opening Hook: the first 65 words must contain a contradiction or mechanism signal.")

    for pattern, message in _INSIDER_PATTERNS:
        if pattern.search(script):
            failures.append(f"Truth Rule: {message}.")
    if re.search(r"\bwe\s+interviewed\b", script, re.I) and not re.search(r"\bsource\b", script, re.I):
        failures.append("Truth Rule: 'we interviewed' requires an explicit source reference.")

    for sentence in re.split(r"(?<=[.!?])\s+", script):
        if _LEGAL_TERMS.search(sentence) and not _LEGAL_ATTRIBUTION.search(sentence):
            failures.append("Legal Attribution: a criminal/legal accusation lacks attribution: " + sentence[:140].strip())

    if re.search(r"\brevenue\b.{0,80}\bpure\s+profit\b|\bprofit\s+(?:is|also\s+known\s+as|means)\s+revenue\b|\brevenue\s+(?:is|also\s+known\s+as|means)\s+profit\b", script, re.I):
        failures.append("Financial Terminology: revenue and profit are being treated as interchangeable.")

    question_positions = [len(re.findall(r"\b[\w’'-]+\b", script[:m.start()])) for m in re.finditer(r"\?", script)]
    if len(question_positions) < 3:
        failures.append(f"Open Loops: found {len(question_positions)} curiosity questions; at least 3 are required.")
    elif (
        question_positions[0] > 500
        or _word_count(script) - question_positions[-1] > 500
        or any(b - a > 500 for a, b in zip(question_positions, question_positions[1:]))
    ):
        failures.append("Open Loops: curiosity questions must be distributed through the script with no gap exceeding 500 words.")
    return failures
