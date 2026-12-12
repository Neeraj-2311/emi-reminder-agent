from collections.abc import Callable

import pytest

from agent.state import CallState, load_borrowers
from evals.config import TODAY

MakeState = Callable[[str], CallState]


@pytest.fixture
def make_state() -> MakeState:
    """Call state for a mock borrower in their preferred language, on TODAY."""

    def make(borrower_id: str) -> CallState:
        b = load_borrowers(TODAY)[borrower_id]
        return CallState(borrower=b, language=b.preferred_language, today=TODAY)

    return make


@pytest.fixture
def state(make_state: MakeState) -> CallState:
    return make_state("B001")
