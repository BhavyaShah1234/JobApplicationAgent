"""One shared reading of what an answer asks of a checkbox (pure logic)."""
import pytest

from jobagent.tools.checkbox_answer import CLEAR, DECLINED, TICK, UNRESOLVED, Box, interpret

YES = "Yes, I have a disability, or have had one in the past"
NO = "No, I do not have a disability and have not had one in the past"
DECLINE = "I do not want to answer"
GROUP = ("frame-1", "form-1", "disability")


def cc305(group=GROUP):
    return [Box(c, group, ident=f"{group}:{i}") for i, c in enumerate((YES, NO, DECLINE))]


def actions(answer, boxes):
    return [interpret(answer, box, boxes).action for box in boxes]


@pytest.mark.parametrize("answer,expected", [
    (NO, [CLEAR, TICK, CLEAR]),                                                    # the owner's own "No" declaration is selected
    ("no, i do not have a disability and have not had one in the past.", [CLEAR, TICK, CLEAR]),
    (YES, [TICK, CLEAR, CLEAR]),
    (DECLINE, [CLEAR, CLEAR, TICK]),
    ("Prefer not to say", [CLEAR, CLEAR, TICK]),                                   # a refusal finds the group's refusing box
    ("I prefer not to answer", [CLEAR, CLEAR, TICK]),
    ("Epilepsy", [UNRESOLVED] * 3),
    ("No disability", [UNRESOLVED] * 3),                                           # not an exact caption: never guessed
])
def test_the_three_box_declaration_group(answer, expected):
    assert actions(answer, cc305()) == expected


def test_the_exact_control_states_the_privacy_projection_already_uses_are_unchanged():
    yes, no, decline = cc305()
    assert [interpret("No", yes, cc305()).action, interpret("No", no, cc305()).action, interpret("Yes", decline, cc305()).action] == \
        [CLEAR, CLEAR, TICK]


@pytest.mark.parametrize("answer", ["checked", "Yes", "true", "agree", "I agree", "Accept", "I have read and agree to the terms *"])
def test_agreements_are_ticked_by_an_affirmative_or_their_own_caption(answer):
    box = Box("I have read and agree to the terms", ("f", "form", "terms"), required=True)
    intent = interpret(answer, box, [box])
    assert intent.action == TICK and intent.matches(True) and not intent.matches(False)


@pytest.mark.parametrize("answer", ["", "unchecked", "No", "false"])
def test_explicit_negatives_clear(answer):
    intent = interpret(answer, Box("Send me job alerts", ("f", "form", "alerts")))
    assert intent.action == CLEAR and intent.matches(False) and not intent.matches(True)


@pytest.mark.parametrize("caption,answer", [
    ("I have a preferred name", "Casey Morgan"), ("I am Hispanic or Latino", "Not Hispanic or Latino"),
    ("Send me job alerts", "maybe"), ("I agree to the terms", "I disagree"), ("Subscribe", "1"), ("", "something"),
])
def test_unsupported_text_never_silently_clears(caption, answer):
    intent = interpret(answer, Box(caption, ("f", "form", "q")))
    assert intent.action == UNRESOLVED and intent.checked is None
    assert not intent.matches(False) and not intent.matches(True)


@pytest.mark.parametrize("answer", ["Prefer not to say", "I prefer not to disclose", "Decline to self-identify"])
def test_an_optional_trait_box_is_left_blank_as_declined_not_answered_no(answer):
    intent = interpret(answer, Box("I am Hispanic or Latino", ("f", "form", "ethnicity")))
    assert intent.action == DECLINED and intent.checked is False
    assert intent.matches(False) and not intent.matches(True)                       # a prechecked one must be unticked


def test_a_missing_answer_is_unresolved_never_an_instruction_to_clear():
    intent = interpret(None, Box("Send me job alerts", ("f", "form", "alerts")))
    assert intent.action == UNRESOLVED and not intent.matches(False)


def test_a_required_box_cannot_express_a_refusal():
    assert interpret("Prefer not to say", Box("I am Hispanic or Latino", ("f", "form", "e"), required=True)).action == UNRESOLVED


def test_a_standalone_refusal_box_is_the_way_to_decline():
    assert interpret("Prefer not to say", Box(DECLINE, ("f", "form", "g"), required=True)).action == TICK


def test_two_refusing_boxes_are_ambiguous_for_every_box():
    boxes = [Box(c, GROUP, ident=str(i)) for i, c in enumerate(("Female", DECLINE, "Prefer not to say"))]
    assert actions("I prefer not to disclose", boxes) == [UNRESOLVED] * 3


def test_duplicate_captions_are_never_resolved_by_position():
    twins = [Box("Remote", GROUP, ident="a"), Box("Remote", GROUP, ident="b"), Box("Onsite", GROUP, ident="c")]
    assert actions("Remote", twins) == [UNRESOLVED] * 3
    assert interpret("Onsite", twins[2], twins).action == TICK


def test_equal_boxes_without_identifiers_still_count_as_two():
    twins = [Box("Remote", GROUP), Box("Remote", GROUP)]
    assert interpret("Remote", twins[0], twins).action == UNRESOLVED


@pytest.mark.parametrize("elsewhere", [("frame-2", "form-1", "disability"), ("frame-1", "form-2", "disability"),
                                       ("frame-1", "form-1", "veteran"), ()])
def test_a_caption_in_another_frame_form_or_question_explains_nothing(elsewhere):
    target = Box(YES, GROUP, ident="t")
    assert interpret(NO, target, [target, Box(NO, elsewhere, ident="x")]).action == UNRESOLVED


def test_a_box_without_a_group_key_has_no_siblings():
    target, other = Box(YES, ident="t"), Box(NO, ident="o")
    assert interpret(NO, target, [target, other]).action == UNRESOLVED


def test_a_boxes_own_caption_wins_over_the_negative_token():
    boxes = [Box("Yes", GROUP, ident="y"), Box("No", GROUP, ident="n")]
    assert actions("No", boxes) == [CLEAR, TICK]
    assert actions("Yes", boxes) == [TICK, CLEAR]                                  # "Yes" never ticks the "No" box as well


@pytest.mark.parametrize("captions,answer,expected", [
    (("I agree", "I do not agree"), "I agree", [TICK, CLEAR]),
    (("Yes", "No", "Prefer not to say"), "yes", [TICK, CLEAR, CLEAR]),
    (("Accept", "Decline"), "Accept", [TICK, CLEAR]),
    (("Yes", "Yes"), "Yes", [UNRESOLVED, UNRESOLVED]),
])
def test_a_sibling_named_by_a_generic_word_takes_it(captions, answer, expected):
    boxes = [Box(c, GROUP, ident=str(i)) for i, c in enumerate(captions)]
    assert actions(answer, boxes) == expected


def test_an_empty_answer_never_matches_an_uncaptioned_sibling():
    boxes = [Box("Send alerts", GROUP, ident="a"), Box("", GROUP, ident="b")]
    assert actions("", boxes) == [CLEAR, CLEAR]
