"""Amounts, dates and times as a person says them, in English and Hindi (Devanagari), and the numbers and dates a caller
said, read back as numerals."""

import re
from contextlib import suppress
from datetime import date, datetime, time
from typing import Literal

Lang = Literal["en", "hi"]
DEVANAGARI = re.compile("[ऀ-ॿ]")

_EN_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()

# Hindi numbers below 100 are irregular, so every one is listed.
_HI_0_99 = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ "
    "दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
    "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस "
    "तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
    "चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास "
    "पचास इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ "
    "साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर "
    "सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी "
    "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी "
    "नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()

_SCALES = {
    "en": ((10_000_000, "crore"), (100_000, "lakh"), (1_000, "thousand"), (100, "hundred")),
    "hi": ((10_000_000, "करोड़"), (100_000, "लाख"), (1_000, "हज़ार"), (100, "सौ")),
}

_EN_ORDINAL_IRREGULAR = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}

_MONTHS = {
    "en": "January February March April May June July August September October November December".split(),
    "hi": "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split(),
}
_WEEKDAYS = {
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    "hi": "सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार".split(),
}
# Hindi "कल" means both yesterday and tomorrow.
_RELATIVE_DAYS = {
    "en": {-1: "yesterday", 0: "today", 1: "tomorrow"},
    "hi": {-1: "कल", 0: "आज", 1: "कल", 2: "परसों"},
}
_THIS = {"en": "this", "hi": "इस"}

_RUPEES = {"en": ("rupee", "rupees"), "hi": ("रुपया", "रुपये")}
_DAYS = {"en": ("day", "days"), "hi": ("दिन", "दिन")}

_HI_LOAN_TYPES = {
    "personal loan": "पर्सनल लोन",
    "two-wheeler loan": "टू-व्हीलर लोन",
    "home loan": "होम लोन",
    "consumer durable loan": "कंज़्यूमर ड्यूरेबल लोन",
}


def _below_100(n: int, lang: Lang) -> str:
    if lang == "hi":
        return _HI_0_99[n]
    if n < 20:
        return _EN_ONES[n]
    tens, ones = divmod(n, 10)
    return _EN_TENS[tens] + (f"-{_EN_ONES[ones]}" if ones else "")


def number_words(n: int, lang: Lang) -> str:
    """Indian grouping: 148200 -> "one lakh forty-eight thousand two hundred"."""
    if n < 0:
        raise ValueError("negative numbers are not spoken here")
    if n < 100:
        return _below_100(n, lang)
    words: list[str] = []
    for value, name in _SCALES[lang]:
        count, n = divmod(n, value)
        if count:
            words += [number_words(count, lang), name]
    if n:
        words.append(_below_100(n, lang))
    return " ".join(words)


def _counted(n: int, forms: dict[str, tuple[str, str]], lang: Lang) -> str:
    one, many = forms[lang]
    return f"{number_words(n, lang)} {one if n == 1 else many}"


def spoken_amount(rupees: int, lang: Lang) -> str:
    return _counted(rupees, _RUPEES, lang)


def en_ordinal(n: int) -> str:
    words = number_words(n, "en")
    head, sep, last = words.rpartition("-")
    if last in _EN_ORDINAL_IRREGULAR:
        last = _EN_ORDINAL_IRREGULAR[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return head + sep + last


def month_name(d: date, lang: Lang) -> str:
    return _MONTHS[lang][d.month - 1]


def spoken_date(d: date, lang: Lang) -> str:
    """Ordinal English ("the fifth of December"), number words in Hindi ("पाँच दिसंबर").

    Hindi days are words so the spoken form never depends on the TTS's number normalisation.
    """
    if lang == "hi":
        return f"{number_words(d.day, 'hi')} {month_name(d, 'hi')}"
    return f"the {en_ordinal(d.day)} of {month_name(d, 'en')}"


def spoken_day(d: date, today: date, lang: Lang) -> str:
    """Relative where a person would say it ("tomorrow", "this Tuesday"), else the date."""
    delta = (d - today).days
    if delta in _RELATIVE_DAYS[lang]:
        return _RELATIVE_DAYS[lang][delta]
    if 2 <= delta <= 6:
        return f"{_THIS[lang]} {_WEEKDAYS[lang][d.weekday()]}"
    return spoken_date(d, lang)


def spoken_day_and_date(d: date, today: date, lang: Lang) -> str:
    """Relative day plus date ("this Tuesday, the fifteenth of December"); just the date if no relative form fits."""
    day, full = spoken_day(d, today, lang), spoken_date(d, lang)
    return full if day == full else f"{day}, {full}"


def spoken_days(n: int, lang: Lang) -> str:
    return _counted(n, _DAYS, lang)


def spoken_time(t: time, lang: Lang) -> str:
    """Clock time as said aloud: "six thirty p.m." / "शाम छह बजकर तीस मिनट"."""
    hour12 = t.hour % 12 or 12
    if lang == "hi":
        period = "सुबह" if 4 <= t.hour < 12 else "दोपहर" if 12 <= t.hour < 16 else "शाम" if 16 <= t.hour < 20 else "रात"
        if t.minute:
            return f"{period} {number_words(hour12, 'hi')} बजकर {number_words(t.minute, 'hi')} मिनट"
        return f"{period} {number_words(hour12, 'hi')} बजे"
    minutes = ""
    if t.minute:
        minutes = f" oh {number_words(t.minute, 'en')}" if t.minute < 10 else f" {number_words(t.minute, 'en')}"
    return f"{number_words(hour12, 'en')}{minutes} {'a.m.' if t.hour < 12 else 'p.m.'}"


def spoken_loan_type(loan_type: str, lang: Lang) -> str:
    return _HI_LOAN_TYPES.get(loan_type, loan_type) if lang == "hi" else loan_type


# For reading numbers a caller said in Hindi. Spellings vary in nukta and chandrabindu, so both sides are compared
# without them; उनासी is a common spelling of 79.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def _plain(word: str) -> str:
    return word.replace("\u093c", "").replace("ँ", "ं")


_HI_HEARD_NUMBERS = {_plain(w): n for n, w in enumerate(_HI_0_99)} | {"उनासी": 79, "छः": 6, _plain("ज़ीरो"): 0}
# Hundreds and thousands are all a date of birth or four digits need; lakh and crore stay words.
_HI_HEARD_SCALES = {_plain(w): n for n, w in _SCALES["hi"] if n <= 1_000}
_HI_HEARD_MONTHS = {_plain(hi): en for hi, en in zip(_MONTHS["hi"], _MONTHS["en"], strict=True)}
# Callers' digits arrive as "दो-एक-शून्य" or "अंक—पाँच"; a hyphen between Latin letters or digits (an ISO date) stays.
_HI_TOKEN_BREAK = re.compile(r"\s+|[—–]+|(?<=[ऀ-ॿ])-(?=[ऀ-ॿ])")


def hindi_numerals(text: str) -> str:
    """Hindi number words and Devanagari digits as numerals, Hindi month names in English, so code can match what a
    caller said: "इक्कीस जून उन्नीस सौ उन्यासी" -> "21 June 1979", "चार आठ दो एक" -> "4 8 2 1"."""
    out: list[str] = []
    total = current = 0
    pending = False

    def flush() -> None:
        nonlocal total, current, pending
        if pending:
            out.append(str(total + current))
        total = current = 0
        pending = False

    for token in filter(None, _HI_TOKEN_BREAK.split(text.translate(_DEVANAGARI_DIGITS))):
        word = _plain(token.strip("।,.?!"))
        if _HI_HEARD_NUMBERS.get(word) == 0:  # a zero is always its own digit: "पाँच शून्य तीन" is 5 0 3, not 5 3
            flush()
            out.append("0")
        elif word in _HI_HEARD_NUMBERS:
            if pending and current % 100:  # "चार आठ" is two digits, not twelve; "उन्नीस सौ उन्यासी" is one number
                flush()
            current += _HI_HEARD_NUMBERS[word]
            pending = True
        elif word in _HI_HEARD_SCALES and pending:
            scale = _HI_HEARD_SCALES[word]
            if scale == 100:
                current *= 100
            else:
                total, current = total + current * scale, 0
        else:
            flush()
            out.append(_HI_HEARD_MONTHS.get(word, token))
    flush()
    return " ".join(out)


_EN_NUMBERS = {w: n for n, w in enumerate(_EN_ONES)} | {w: 10 * n for n, w in enumerate(_EN_TENS) if n >= 2}
_EN_DIGIT = "|".join(_EN_ONES[:10])
_EN_BELOW_100 = rf"(?:{'|'.join(_EN_TENS[2:])})(?:[\s-]+(?:{'|'.join(_EN_ONES[1:10])}))?|{'|'.join(_EN_ONES)}"
# Birth years as said in English: "nineteen ninety-five", "nineteen oh five", "two thousand and three". Not "twenty
# ...": "twenty five" is far more often a day than 2005.
_EN_YEAR = re.compile(
    rf"\b(?:nineteen[\s-]+(?:(?:oh|o)[\s-]+(?P<oh>{_EN_DIGIT})|(?P<pair>{_EN_BELOW_100}))"
    rf"|two thousand(?:[\s-]+and)?(?:[\s-]+(?P<after>{_EN_BELOW_100}))?)\b",
    re.I,
)
_EN_NUMBER = re.compile(rf"\b(?:(?P<times>double|triple)\s+)?(?P<number>{_EN_BELOW_100})\b", re.I)
# "oh" is a zero only between numbers ("five five oh three"); elsewhere it is "oh".
_EN_OH = re.compile(r"(?<=\d)(?P<gap>[\s,]+)(?:oh|o)\b(?=[\s,-]+\d)", re.I)


def _en_below_100(words: str) -> int:
    return sum(_EN_NUMBERS[w] for w in re.split(r"[\s-]+", words.lower()))


def _en_year(m: re.Match[str]) -> str:
    if m["oh"] or m["pair"]:
        return str(1900 + _en_below_100(m["oh"] or m["pair"]))
    return str(2000 + (_en_below_100(m["after"]) if m["after"] else 0))


def _en_number(m: re.Match[str]) -> str:
    times = {"double": 2, "triple": 3}.get((m["times"] or "").lower(), 1)
    return " ".join([str(_en_below_100(m["number"]))] * times)


def said_numbers(text: str) -> str:
    """A caller's words with the numbers below a hundred and the years a date of birth or four digits are said with
    turned into numerals, in Hindi (hindi_numerals) and English: "nine july nineteen ninety five" -> "9 july 1995",
    "twenty-one oh six seventy-nine" -> "21 0 6 79", "double six two one" -> "6 6 2 1". "thousand" and up stay
    words."""
    numerals = _EN_NUMBER.sub(_en_number, _EN_YEAR.sub(_en_year, hindi_numerals(text)))
    return _EN_OH.sub(lambda m: f"{m['gap']}0", numerals)


def digit_groups(text: str) -> list[str]:
    """Runs of digits, joined across spaces and commas: "4, 8 2 1 or 09/07/1995" -> ["4821", "09", "07", "1995"]."""
    return [re.sub(r"[\s,]", "", run) for run in re.findall(r"\d+(?:[\s,]+\d+)*", text)]


_WRITTEN_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y")
_EN_MONTH_NUMBERS = {name: i for i, m in enumerate(_MONTHS["en"], 1) for name in (m.lower(), m[:3].lower())}
# A date said day first, as words or read off a form: "21 June 1979", "21st of June, 79", "21 0 6 79", "21/06/1979".
# Not after a lone digit: "2 1 0 6 79" is digits read one by one (a digit run below), not the 1st of June.
_SAID_DATE = re.compile(
    r"(?<!\d)(?<!\d\s)(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?[\s,/.-]+(?P<month>\d{1,2}|0\s\d|[A-Za-z]+)[\s,/.-]+"
    r"(?P<year>\d{4}|\d{2})(?!\d)",
    re.I,
)
# "19" or "20" alone is a year cut off after its first half ("nineteen nin"), not a year.
_YEAR_STARTS = ("19", "20")


def written_date(text: str) -> date | None:
    """The date the whole text is, in a common written form: "1990-03-14", "14/03/1990", "March 14th, 1990"."""
    cleaned = " ".join(re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.replace(",", " "), flags=re.I).split())
    for fmt in _WRITTEN_DATE_FORMATS:
        with suppress(ValueError):
            return datetime.strptime(cleaned, fmt).date()
    return None


def _date_of(day: str, month: str, year: str, expected_year: int) -> date | None:
    """A date from its said parts. A two-digit year is `expected_year` when its last two digits agree, so "21 6 79"
    is a full date for 1979; any other two digits stand for a year in the 1900s."""
    if year in _YEAR_STARTS:
        return None
    if not month.isdigit():
        if (number := _EN_MONTH_NUMBERS.get(month.lower())) is None:
            return None
        month = str(number)
    yy = int(year)
    full_year = yy if len(year) == 4 else expected_year if yy == expected_year % 100 else 1900 + yy
    with suppress(ValueError):
        return date(full_year, int(month), int(day))
    return None


def dates_and_four_digits(text: str, expected_year: int) -> list[set[date | str]]:
    """Each date or four-digit number in a caller's numerals (said_numbers), as its readings. "1 2 34" is both a date
    and four digits: one answer with two readings, not two answers. A run of six or eight digits is a date read digit
    by digit."""
    found: list[set[date | str]] = []

    def take(m: re.Match[str]) -> str:
        if (d := _date_of(m["day"], m["month"].replace(" ", ""), m["year"], expected_year)) is None:
            return m.group(0)
        found.append({d, re.sub(r"\D", "", m.group(0))})
        return " ; "

    for run in digit_groups(_SAID_DATE.sub(take, text)):
        if len(run) == 4:
            found.append({run})
        elif len(run) in (6, 8) and (d := _date_of(run[:2], run[2:4], run[4:], expected_year)) is not None:
            found.append({d})
    return found


def mostly_devanagari(text: str) -> bool:
    """Hindi as Soniox and the simulator write it: more Devanagari letters than Latin ones (English loanwords ok)."""
    return len(DEVANAGARI.findall(text)) > len(re.findall("[A-Za-z]", text))
