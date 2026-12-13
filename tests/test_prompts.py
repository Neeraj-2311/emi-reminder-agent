import re

from agent.lifecycle import SILENCE_LADDER, silence_line
from agent.prompts import (
    HI_PHRASING,
    STIFF_HINDI,
    closing_prompt,
    greeting,
    link_filler,
    reminder_line,
    reminder_opening,
    reminder_prompt,
    uncounted_reply,
    verify_failed_line,
    verify_prompt,
    verify_question,
)
from agent.speech import DEVANAGARI
from tests.conftest import MakeState


def test_verify_prompt_holds_no_loan_details(make_state: MakeState) -> None:
    for borrower_id in ("B001", "B004"):
        state = make_state(borrower_id)
        prompt = verify_prompt(state).lower()
        b = state.borrower
        assert b.first_name.lower() in prompt
        for secret in (b.loan_type, b.loan_id, b.phone_last4, b.dob.isoformat(), b.full_name.split()[-1]):
            assert secret.lower() not in prompt
        assert "rupee" not in prompt and "december" not in prompt and "november" not in prompt


def test_reminder_lines(make_state: MakeState) -> None:
    assert reminder_line(make_state("B001"), "en") == (
        "Your personal loan EMI of twelve thousand five hundred rupees is due this Tuesday, the fifteenth of December."
    )
    assert reminder_line(make_state("B001"), "hi") == (
        "आपके पर्सनल लोन की बारह हज़ार पाँच सौ रुपये की ईएमआई इस मंगलवार, पंद्रह दिसंबर को ड्यू है।"
    )
    assert reminder_line(make_state("B004"), "en") == (
        "Your home loan EMI of forty-eight thousand two hundred rupees was due on the tenth of November and is "
        "thirty-two days overdue, with ninety-six thousand four hundred rupees outstanding in total."
    )
    assert reminder_line(make_state("B004"), "hi").endswith("कुल मिलाकर छियानवे हज़ार चार सौ रुपये पेंडिंग हैं।")
    assert reminder_line(make_state("B002"), "hi") == (
        "आपके टू-व्हीलर लोन की तीन हज़ार चार सौ पचास रुपये की ईएमआई सात दिसंबर को ड्यू थी, जो पाँच दिन से पेंडिंग है।"
    )


def test_code_written_hindi_avoids_stiff_words(make_state: MakeState) -> None:
    states = [make_state(b) for b in ("B002", "B003", "B004", "B007")]
    lines = [greeting(s) + reminder_opening(s) for s in states]
    lines += [verify_question("hi"), verify_failed_line("hi")] + [
        uncounted_reply(s, d, "hi") for s in (False, True) for d in (False, True)
    ]
    lines += [silence_line(step, "hi") for step in range(len(SILENCE_LADDER))]
    lines += [natural for _, natural in HI_PHRASING.values()] + [link_filler("hi") for _ in range(20)]
    names = "|".join(s.borrower.name_hi for s in states)
    for line in lines:
        assert not [w for w in STIFF_HINDI if w in line], line
        # जी only as an honorific after a name: as a filler ("थैंक यू जी") it sounded staged in calls.
        assert "जी" not in re.sub(rf"({names}) जी", "", line), line


def test_reminder_prompt_follows_call_language(make_state: MakeState) -> None:
    state = make_state("B003")
    assert "दो हज़ार एक सौ निन्यानवे रुपये" in reminder_prompt(state)
    state.language = "en"
    prompt = reminder_prompt(state)
    assert "two thousand one hundred ninety-nine rupees" in prompt and "रुपये" not in prompt


def test_reminder_opening_thanks_reminds_then_asks(make_state: MakeState) -> None:
    state = make_state("B001")
    assert reminder_opening(state) == (
        f"Thanks for confirming. {reminder_line(state, 'en')} How are you planning to make the payment?"
    )
    state.language = "hi"
    assert reminder_opening(state).startswith("थैंक यू, कन्फ़र्म हो गया। आपके पर्सनल लोन")
    assert reminder_opening(state).endswith("तो पेमेंट का क्या प्लान है?")


def test_link_filler_follows_language_and_never_repeats() -> None:
    previous = None
    for _ in range(30):
        line = link_filler("hi", previous)
        assert line != previous and DEVANAGARI.search(line)
        previous = line
    assert not DEVANAGARI.search(link_filler("en"))


def test_closing_prompt_holds_no_task_and_follows_language(make_state: MakeState) -> None:
    state = make_state("B001")
    state.language = "hi"
    prompt = closing_prompt(state)
    assert "In everyday spoken Hindi with English words, all in Devanagari (a goodbye like" in prompt
    assert "कॉल कर लेगा" not in prompt
    assert "थैंक यू, आपका दिन अच्छा रहे।" in prompt and "at most two short sentences" in prompt
    assert "Ask nothing" in prompt
    assert "verify_identity" not in prompt and "date of birth" not in prompt


def test_greeting_is_in_one_script_per_language(make_state: MakeState) -> None:
    assert greeting(make_state("B001")) == "Hello, this is Neha calling from Lumen Finance. Am I speaking with Rahul?"
    hi = greeting(make_state("B007"))
    assert hi == "हेलो, नमस्ते। मैं लुमेन फ़ाइनेंस से नेहा बोल रही हूँ। क्या मेरी बात रमेश जी से हो रही है?"
    assert not re.search("[A-Za-z]", hi)
    assert "रमेश" in verify_prompt(make_state("B007"))


def test_hindi_style_guide_and_reask_follow_call_language(make_state: MakeState) -> None:
    prompt = verify_prompt(make_state("B007"))
    assert "Never say कृपया" in prompt and "हमारी टीम से कोई आपको कॉल कर लेगा।" in prompt
    assert uncounted_reply(False, False, "hi").endswith('"सॉरी, क्या आप पूरी डेट ऑफ़ बर्थ बता देंगे? दिन, महीना और साल।"')
    assert "registered mobile number, then?" in uncounted_reply(True, False, "en")
    assert "say them again" in uncounted_reply(False, True, "en")  # digits caller: digits again first
    assert "date of birth, then?" in uncounted_reply(True, True, "en")
