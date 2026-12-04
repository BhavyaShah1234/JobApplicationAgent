"""The education validation reply is accepted only exactly, and only for a validation-mode call."""
import pytest

from jobagent.tools import oracle_validation as V

MARKER = "IRC-Education Validation Successful (IRC--1)"


def test_the_constant_is_the_portals_published_literal():
    assert V.EDUCATION_MARKER == MARKER and len(MARKER) == 44


def test_exact_mode_status_and_body_pass_validation_only():
    assert V.classify_education("Y", 400, MARKER) == "validation_passed"
    assert not any(word in V.PASSED for word in ("saved", "created", "updated", "stored", "accepted"))


@pytest.mark.parametrize("text", [
    "", " ", MARKER + " ", " " + MARKER, MARKER + "\n", MARKER + "\nAnother error", "Error: " + MARKER, MARKER.lower(),
    MARKER[:-1], f'"{MARKER}"', "IRC-Skill Validation Successful (IRC--1)", "IRC-PreviousExp Validation Successful (IRC--1)",
    "La validation de la formation a réussi (IRC--1)", '{"message": "' + MARKER + '"}',
])
def test_any_other_readable_400_body_is_rejected(text):
    assert V.classify_education("Y", 400, text) == "rejected"


@pytest.mark.parametrize("mode", [None, "", "N", "y", " Y", "Y ", "Yes", "true", True, ["Y"]])
def test_without_exactly_validation_mode_nothing_is_granted(mode):
    assert V.classify_education(mode, 400, MARKER) == "unknown"


@pytest.mark.parametrize("status", [None, 0, 200, 201, 204, 401, 403, 404, 409, 500, "400", 400.0, True])
def test_any_other_status_is_unknown(status):
    assert V.classify_education("Y", status, MARKER) == "unknown"


@pytest.mark.parametrize("text", [None, MARKER.encode(), 44, ["x"], {}])
def test_an_unreadable_body_is_unknown(text):
    assert V.classify_education("Y", 400, text) == "unknown"
