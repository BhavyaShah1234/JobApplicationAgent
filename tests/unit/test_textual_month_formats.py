"""A date mask with a textual month ('dd mon yyyy', observed on a live BambooHR form) must be rendered from the exact source date, never
typed with the placeholder word left in it, and no date part is ever invented. Numeric formats and today's behaviour are unchanged.

The pure matrix runs from_fact; the browser cases fill a real input that, like the observed mask, keeps only '<dd> <Mon> <yyyy>'."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling.facts import FIRST_DAY_POLICY, Fact, from_fact
from jobagent.tools import forms
from jobagent.tools.forms import Field


def field(fmt, kind="text", label="Date Available", section="Application"):
    return Field(id=1, kind=kind, label=label, section=section, format=fmt)


def fact(value, aliases=("Date Available",), section="", policy=False):
    return Fact(id="applicant/date", aliases=list(aliases), value=value, source="applicant/date", section=section,
                date_policy=FIRST_DAY_POLICY if policy else "", policy_fact_id="applicant/date-policy" if policy else "")


@pytest.mark.parametrize("fmt,expected", [
    ("dd mon yyyy", "07 Dec 2026"), ("DD Mon YYYY", "07 Dec 2026"), ("DD MON YYYY", "07 Dec 2026"), ("DD-Mon-YYYY", "07-Dec-2026"),
    ("DD MMM YYYY", "07 Dec 2026"), ("MMM DD, YYYY", "Dec 07, 2026"), ("MMMM DD, YYYY", "December 07, 2026"), ("DD MMMM YYYY", "07 December 2026"),
    ("DD.Mon.YY", "07.Dec.26"), ("MON YYYY", "Dec 2026"), ("MMM-YY", "Dec-26"), ("MMMM YYYY", "December 2026"),
])
def test_textual_month_masks_render_from_the_exact_source_date(fmt, expected):
    result = from_fact(field(fmt), fact("2026-12-07"))
    assert result.value == expected and result.fact_id == "applicant/date", (fmt, result)


def test_the_month_comes_from_the_source_not_from_the_weekday_or_locale():
    assert from_fact(field("DD Mon YYYY"), fact("2026-06-01")).value == "01 Jun 2026"        # a Monday: 'Mon' is still the month
    assert from_fact(field("DD Mon YYYY"), fact("2026-05-05")).value == "05 May 2026"
    for source in ("12/07/2026", "December 07, 2026"):                                       # the other exact source spellings
        assert from_fact(field("dd mon yyyy"), fact(source)).value == "07 Dec 2026", source


@pytest.mark.parametrize("fmt,expected", [
    ("MM/DD/YYYY", "12/07/2026"), ("DD/MM/YYYY", "07/12/2026"), ("YYYY-MM-DD", "2026-12-07"), ("DD.MM.YYYY", "07.12.2026"), ("MM/YYYY", "12/2026"),
    ("MM/YY", "12/26"), ("YYYY", "2026"), ("YY", "26"), ("YYYYMMDD", "20261207"), ("mm-dd-yyyy", "12-07-2026"),
    ("Select date (MM/DD/YYYY)", "SELECT DATE (12/07/2026)"),                                 # prose hints render exactly as before
])
def test_numeric_masks_and_prose_hints_are_unchanged(fmt, expected):
    assert from_fact(field(fmt), fact("2026-12-07")).value == expected, fmt


def test_a_date_input_is_still_iso():
    assert from_fact(field("dd mon yyyy", kind="date"), fact("2026-12-07")).value == "2026-12-07"


@pytest.mark.parametrize("fmt", ["DD MONTH YYYY", "Mon, DDth YYYY", "DD Mon YYYY (e.g. 07 Dec 2026)", "DD MMMMM YYYY", "DD MM YYYY HH",
                                 "MM/DD/JJJJ", "M/D/YYYY", "DD Mon YYYY HH"])
def test_a_mask_with_a_placeholder_we_cannot_render_is_refused_not_typed(fmt):
    result = from_fact(field(fmt), fact("2026-12-07"))
    assert result.value is None and result.reason == "unsupported date format", (fmt, result)


@pytest.mark.parametrize("fmt", ["dd mon yyyy", "DD MMM YYYY"])
def test_a_month_only_or_year_only_source_never_invents_a_day(fmt):
    for source in ("2026-12", "December 2026", "2026"):
        result = from_fact(field(fmt), fact(source))
        assert result.value is None and result.reason == "exact day missing from source", (fmt, source, result)


def test_the_owner_approved_first_day_policy_applies_to_textual_masks_exactly_as_to_numeric_ones():
    employment = field("DD Mon YYYY", label="Start Date", section="Work Experience 1")
    source = fact("2026-12", aliases=("Start Date",), section="Work Experience 1", policy=True)
    result = from_fact(employment, source)
    assert result.value == "01 Dec 2026" and "first-day approximation" in result.source and "applicant/date-policy" in result.fact_id
    assert from_fact(employment, fact("2026-12", aliases=("Start Date",), section="Work Experience 1")).value is None      # without the policy
    assert from_fact(field("DD Mon YYYY"), fact("2026-12", policy=True)).value is None                                    # outside employment/education


@pytest.mark.parametrize("fmt", ["MON YYYY", "MMM YY", "MMMM YYYY"])
def test_a_month_year_textual_mask_takes_a_month_source_and_never_a_bare_year(fmt):
    ok = from_fact(field(fmt), fact("2026-12"))
    assert ok.value and ok.value.startswith("Dec"), (fmt, ok)
    assert from_fact(field(fmt), fact("2026")).value is None                                  # no month is invented from a year
    assert from_fact(field(fmt), fact("next spring")).value is None


def test_a_month_only_textual_hint_never_invents_a_month_from_a_year():
    assert from_fact(field("MON"), fact("2026")).value is None


def test_an_ongoing_optional_employment_end_date_stays_empty_for_textual_masks():
    end = field("DD Mon YYYY", label="End Date", section="Work Experience 1")
    result = from_fact(end, fact("Present", aliases=("End Date",), section="Work Experience 1"))
    assert result.value == "" and "ongoing" in result.reason


def test_a_hint_without_date_tokens_is_not_treated_as_a_date():
    assert from_fact(field("XXX-XXX-XXXX", label="Phone"), fact("555-111-2222", aliases=("Phone",))).value == "555-111-2222"


# --- a real input that behaves like the observed mask -------------------------------------------------------------------------------

MASKED = """<form onsubmit="window.sent=true;return false"><label for=d>Date Available</label>
<input id=d placeholder="dd mon yyyy"></form><script>
// Keeps digits and spaces, and a month only when it is a real English abbreviation (the observed field turned 'MON' into 'M').
const months=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
d.addEventListener('input',()=>{const m=d.value.match(/^(\\d{0,2} ?)([A-Za-z]*)( ?\\d{0,4})$/);
 if(!m)return; if(m[2] && !months.includes(m[2])) d.value=m[1]+m[2].slice(0,1)+m[3];});
</script>"""


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            yield browser.new_page()
        finally:
            browser.close()


def read(page):
    page.set_content(MASKED)
    view = forms.read_page(page)
    return view, next(f for f in view.fields if f.label == "Date Available")


def test_the_real_masked_field_takes_the_rendered_source_date_with_exact_readback(page):
    view, target = read(page)
    assert target.format.lower() == "dd mon yyyy"                                             # the reader gives the placeholder as the format
    decision = from_fact(target, fact("2026-12-07"))
    assert decision.value == "07 Dec 2026"
    assert forms.fill_field(page, view, target, decision.value, {}) == "07 Dec 2026"
    assert page.input_value("#d") == "07 Dec 2026" and not page.evaluate("!!window.sent")


def test_the_literal_placeholder_word_is_what_the_mask_rejects(page):
    """The observed failure: the unrendered mask word does not survive the field, so an exact readback of it can never match."""
    view, target = read(page)
    forms.fill_field(page, view, target, "07 MON 2026", {})
    assert page.input_value("#d") == "07 M 2026"                                              # what the live run read back
