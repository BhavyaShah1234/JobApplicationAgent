"""A custom role=radio button (no native input, no label) may update aria-checked shortly after its click. The same held control is
read again before anything else is tried; a replaced control or group ends the attempt."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.tools import forms


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(channel="chrome", headless=True)
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    context.jobagent_policy = lambda _: None
    page = context.new_page()
    yield page
    context.close()


def pills(page, behaviour):
    option = ('<li role="presentation"><button type="button" role="radio" aria-checked="false" class="cx-select-pill-section">'
              '<span>{}</span></button></li>')
    page.set_content(f'''<form onsubmit="window.sent=true;return false"><div>Most recent or current education</div>
      <ul role="radiogroup" class="cx-select-pills-container" aria-label="Most recent or current education">{option.format("Yes")}
      {option.format("No")}</ul><ul role="radiogroup" aria-label="Another question">{option.format("Maybe")}{option.format("Never")}</ul></form>
      <script>window.clicks={{}};
      const pick=b=>b.closest('ul').querySelectorAll('button').forEach(x=>x.setAttribute('aria-checked',String(x===b)));
      document.addEventListener('click',e=>{{const b=e.target.closest('button[role=radio]'); if(!b)return;
        const t=b.textContent.trim(); window.clicks[t]=(window.clicks[t]||0)+1; {behaviour}}});</script>''')
    view = forms.read_page(page)
    return view, next(f for f in view.fields if f.kind == "radio" and "Yes" in f.options)


def checked(page):
    return page.eval_on_selector_all('button[aria-checked=true]', 'x=>x.map(e=>e.textContent.trim())')


@pytest.mark.parametrize("answer", ["Yes", "No"])
@pytest.mark.parametrize("behaviour", ["pick(b);", "setTimeout(()=>pick(b),120);"], ids=["immediate", "async"])
def test_a_selection_finishes_with_one_click(page, answer, behaviour):
    view, target = pills(page, behaviour)
    assert forms.fill_field(page, view, target, answer, {}) == answer
    page.wait_for_timeout(200)
    assert page.evaluate("window.clicks") == {answer: 1} and checked(page) == [answer]
    assert not page.evaluate("!!window.sent")


def test_a_choice_that_never_changes_still_fails_and_touches_no_neighbour(page):
    view, target = pills(page, "")
    with pytest.raises(Exception):
        forms.fill_field(page, view, target, "Yes", {})
    assert set(page.evaluate("window.clicks")) == {"Yes"} and checked(page) == [] and not page.evaluate("!!window.sent")


@pytest.mark.parametrize("replaced", ["b", "b.closest('ul')"], ids=["control", "group"])
def test_a_replaced_control_or_group_is_never_accepted_or_clicked_again(page, replaced):
    behaviour = ("setTimeout(()=>{const old=%s; const copy=old.cloneNode(true); old.replaceWith(copy);"
                 "const twin=copy.matches('button')?copy:[...copy.querySelectorAll('button')].find(x=>x.textContent.trim()===t);"
                 "pick(twin);},120);") % replaced
    view, target = pills(page, behaviour)
    with pytest.raises(forms.FillError, match="replaced"):
        forms.fill_field(page, view, target, "Yes", {})
    assert page.evaluate("window.clicks") == {"Yes": 1} and not page.evaluate("!!window.sent")
