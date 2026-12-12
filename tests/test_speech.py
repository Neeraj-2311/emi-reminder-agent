from datetime import date, time

import pytest

from agent.speech import (
    dates_and_four_digits,
    digit_groups,
    hindi_numerals,
    mostly_devanagari,
    number_words,
    said_numbers,
    spoken_amount,
    spoken_date,
    spoken_day,
    spoken_day_and_date,
    spoken_days,
    spoken_loan_type,
    spoken_time,
    written_date,
)
from evals.config import TODAY


@pytest.mark.parametrize(
    ("n", "en", "hi"),
    [
        (0, "zero", "शून्य"),
        (21, "twenty-one", "इक्कीस"),
        (99, "ninety-nine", "निन्यानवे"),
        (100, "one hundred", "एक सौ"),
        (2199, "two thousand one hundred ninety-nine", "दो हज़ार एक सौ निन्यानवे"),
        (100_000, "one lakh", "एक लाख"),
        (
            12_34_56_789,
            "twelve crore thirty-four lakh fifty-six thousand seven hundred eighty-nine",
            "बारह करोड़ चौंतीस लाख छप्पन हज़ार सात सौ नवासी",
        ),
    ],
)
def test_number_words(n: int, en: str, hi: str) -> None:
    assert number_words(n, "en") == en
    assert number_words(n, "hi") == hi


def test_amounts() -> None:
    assert spoken_amount(12500, "en") == "twelve thousand five hundred rupees"
    assert spoken_amount(148200, "en") == "one lakh forty-eight thousand two hundred rupees"
    assert spoken_amount(12500, "hi") == "बारह हज़ार पाँच सौ रुपये"
    assert spoken_amount(96400, "hi") == "छियानवे हज़ार चार सौ रुपये"
    assert spoken_amount(1, "en") == "one rupee"
    assert spoken_amount(1, "hi") == "एक रुपया"


def test_negative_amount_rejected() -> None:
    with pytest.raises(ValueError):
        number_words(-5, "en")


@pytest.mark.parametrize(
    ("d", "en"),
    [
        (date(2026, 12, 5), "the fifth of December"),
        (date(2026, 12, 1), "the first of December"),
        (date(2026, 12, 12), "the twelfth of December"),
        (date(2026, 11, 20), "the twentieth of November"),
        (date(2026, 1, 22), "the twenty-second of January"),
        (date(2026, 3, 31), "the thirty-first of March"),
    ],
)
def test_spoken_date_en(d: date, en: str) -> None:
    assert spoken_date(d, "en") == en


def test_spoken_date_hi() -> None:
    assert spoken_date(date(2026, 12, 5), "hi") == "पाँच दिसंबर"
    assert spoken_date(date(2027, 2, 14), "hi") == "चौदह फ़रवरी"


def test_relative_days() -> None:
    assert spoken_day(TODAY, TODAY, "en") == "today"
    assert spoken_day(date(2026, 12, 13), TODAY, "en") == "tomorrow"
    assert spoken_day(date(2026, 12, 11), TODAY, "en") == "yesterday"
    assert spoken_day(date(2026, 12, 15), TODAY, "en") == "this Tuesday"
    assert spoken_day(date(2026, 12, 20), TODAY, "en") == "the twentieth of December"
    assert spoken_day(date(2026, 12, 10), TODAY, "en") == "the tenth of December"
    assert spoken_day(date(2026, 12, 18), TODAY, "en") == "this Friday"
    assert spoken_day(date(2026, 12, 11), TODAY, "hi") == spoken_day(date(2026, 12, 13), TODAY, "hi") == "कल"
    assert spoken_day(date(2026, 12, 14), TODAY, "hi") == "परसों"
    assert spoken_day(date(2026, 12, 15), TODAY, "hi") == "इस मंगलवार"
    assert spoken_day_and_date(date(2026, 12, 15), TODAY, "en") == "this Tuesday, the fifteenth of December"
    assert spoken_day_and_date(date(2026, 12, 25), TODAY, "en") == "the twenty-fifth of December"


def test_days_and_times() -> None:
    assert spoken_days(1, "en") == "one day"
    assert spoken_days(32, "en") == "thirty-two days"
    assert spoken_days(7, "hi") == "सात दिन"
    assert spoken_days(1, "hi") == "एक दिन"
    assert spoken_time(time(18, 0), "en") == "six p.m."
    assert spoken_time(time(9, 5), "en") == "nine oh five a.m."
    assert spoken_time(time(18, 30), "en") == "six thirty p.m."
    assert spoken_time(time(0, 0), "en") == "twelve a.m."
    assert spoken_time(time(18, 0), "hi") == "शाम छह बजे"
    assert spoken_time(time(10, 15), "hi") == "सुबह दस बजकर पंद्रह मिनट"


def test_loan_type() -> None:
    assert spoken_loan_type("two-wheeler loan", "hi") == "टू-व्हीलर लोन"
    assert spoken_loan_type("home loan", "en") == "home loan"


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("इक्कीस जून उन्नीस सौ उन्यासी", "21 June 1979"),
        ("सत्रह अप्रैल उन्नीस सौ बहत्तर", "17 April 1972"),
        ("चार आठ दो एक", "4 8 2 1"),
        ("पाँच पाँच शून्य तीन", "5 5 0 3"),
        ("पाँच पाँच ज़ीरो तीन", "5 5 0 3"),
        ("शून्य शून्य एक", "0 0 1"),
        ("अंक—दो-एक-शून्य-छह", "अंक 2 1 0 6"),
        ("इक्कीस छह उन्यासी", "21 6 79"),
        ("दो हज़ार पांच", "2005"),
        ("दो लाख", "2 लाख"),
        ("नंबर ३३५७ है", "नंबर 3357 है"),
        ("my date of birth is 14 March 1990", "my date of birth is 14 March 1990"),
    ],
)
def test_hindi_numerals(heard: str, expected: str) -> None:
    assert hindi_numerals(heard) == expected


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("nine july nineteen ninety five", "9 july 1995"),
        ("nine july nineteen nin", "9 july 19 nin"),
        ("twenty five december nineteen ninety-eight", "25 december 1998"),
        ("twenty-one six seventy-nine", "21 6 79"),
        ("twenty-one oh six seventy-nine", "21 0 6 79"),
        ("five five oh three", "5 5 0 3"),
        ("five, five, zero, three", "5, 5, 0, 3"),
        ("Oh, I see. Nineteen oh five", "Oh, I see. 1905"),
        ("born in nineteen oh five", "born in 1905"),
        ("two thousand and three", "2003"),
        ("double six two one", "6 6 2 1"),
        ("इक्कीस जून उन्नीस सौ उन्यासी", "21 June 1979"),
        ("Yes, this is Kavya.", "Yes, this is Kavya."),
    ],
)
def test_said_numbers(heard: str, expected: str) -> None:
    assert said_numbers(heard) == expected


def test_digit_groups() -> None:
    assert digit_groups("4, 8 2 1 or 09/07/1995") == ["4821", "09", "07", "1995"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1990-03-14", date(1990, 3, 14)),
        ("14/03/1990", date(1990, 3, 14)),
        ("14th March, 1990", date(1990, 3, 14)),
        ("March 14th, 1990", date(1990, 3, 14)),
        ("14 Mar 1990", date(1990, 3, 14)),
        ("14 March 1990 or 15 March 1990", None),
        ("4821", None),
    ],
)
def test_written_date(text: str, expected: date | None) -> None:
    assert written_date(text) == expected


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("21 June 1979", [{date(1979, 6, 21), "211979"}]),
        ("21st of jun, 79", [{date(1979, 6, 21), "2179"}]),
        ("21 0 6 79", [{date(1979, 6, 21), "210679"}]),
        ("21 6 78", [{date(1978, 6, 21), "21678"}]),  # another two-digit year is a 1900s year
        ("2 1 0 6 7 9", [{date(1979, 6, 21)}]),  # digit by digit
        ("1 2 34", [{date(1934, 2, 1), "1234"}]),
        ("21 June 19", []),  # a year cut off after "nineteen"
        ("21 Juno 1979", [{"1979"}]),  # not a month: only the year is read
        ("4821 or 5503", [{"4821"}, {"5503"}]),
    ],
)
def test_dates_and_four_digits(said: str, expected: list[set[date | str]]) -> None:
    assert dates_and_four_digits(said, expected_year=1979) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("आप हिंदी में बात कर सकती हैं? मैं परसों पेमेंट कर दूँगी।", True),
        ("haan main bank app se payment कर दूँगी", False),
        ("Okay, send the link.", False),
    ],
)
def test_mostly_devanagari(text: str, expected: bool) -> None:
    assert mostly_devanagari(text) is expected
