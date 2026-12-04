"""A terms dialog may be visible before its title and Agree button have rendered. The first dialog seen is held and given a short time;
anything unsafe, or any exchange of the dialog, the address or the button, refuses without a click."""
import time

import pytest

from jobagent.tools import forms
from test_terms_checkbox import page  # noqa: F401  (fixture)


def fixture(page, after, later="", delay=300, title="", body="", button_type="button"):
    """A dialog that opens EMPTY (or with `title`/`body`); `after` is its content `delay` ms later; `later` is script run then."""
    page.set_content(f'''<form id=app onsubmit="window.sent=true;return false">
      <label id=owner>I agree with the terms and conditions<input id=terms type=checkbox style="opacity:0" required></label></form>
      <div id=dlg role=dialog style="display:none;width:300px;min-height:60px">{title}{body}</div><script>
      window.accepts=0;
      owner.onclick=e=>{{e.preventDefault(); dlg.style.display='block';
        setTimeout(()=>{{ dlg.insertAdjacentHTML('beforeend', {after!r}); {later} }},{delay});}};
      document.addEventListener('click',e=>{{const b=e.target.closest('button'); if(!b||!/agree/i.test(b.textContent))return;
        e.preventDefault(); window.accepts++; terms.checked=true; dlg.style.display='none';}});
      </script>''')
    view = forms.read_page(page)
    return view, next(f for f in view.fields if f.kind == "checkbox")


def agree(kind="button", extra=""):
    return f'<button type="{kind}" {extra}>Agree</button>'


READY = "<h2>Terms and Conditions</h2>" + agree()


def refused(page, view, target, code):
    started = time.monotonic()
    with pytest.raises(forms.FillError, match=r"\[" + code + r"\]"):
        forms.fill_field(page, view, target, "checked", {})
    assert page.evaluate("window.accepts") == 0 and not page.locator("#terms").is_checked() and not page.evaluate("!!window.sent")
    return time.monotonic() - started


@pytest.mark.parametrize("first,after", [("", READY), ("<h2>Terms and Conditions</h2>", agree())], ids=["empty", "button later"])
def test_a_dialog_that_finishes_rendering_is_accepted_once(page, first, after):  # noqa: F811
    view, target = fixture(page, after, title=first)
    assert forms.fill_field(page, view, target, "checked", {}) == "checked"
    assert page.evaluate("window.accepts") == 1 and page.locator("#terms").is_checked() and not page.evaluate("!!window.sent")


@pytest.mark.parametrize("after,code", [("<p>Loading</p>", "title_missing"), ("<h2>Terms and Conditions</h2>", "agree_missing")])
def test_a_dialog_that_never_becomes_ready_is_refused_within_the_short_budget(page, after, code):  # noqa: F811
    view, target = fixture(page, after)
    assert refused(page, view, target, code) < 15


@pytest.mark.parametrize("later,code", [
    ("dlg.replaceWith(dlg.cloneNode(true));", "dialog_replaced"),
    ("dlg.style.display='none';", "dialog_replaced"),
    ("document.body.insertAdjacentHTML('beforeend','<div role=dialog>Other</div>');", "several_dialogs"),
    ("history.pushState({},'','#moved');", "changed"),
])
def test_an_exchanged_dialog_or_page_while_waiting_is_never_accepted(page, later, code):  # noqa: F811
    view, target = fixture(page, READY, later=later)
    refused(page, view, target, code)


@pytest.mark.parametrize("after,code", [
    (READY + "<input type=password>", "control_present"), (READY + "<iframe></iframe>", "control_present"),
    (READY + "<p>Verify you are human</p>", "human_verification"), (READY + "<custom-viewer></custom-viewer>", "custom_element"),
    (READY + agree(), "several_agree"), ("<h2>Terms and Conditions</h2>" + agree(extra="disabled"), "agree_disabled"),
    ("<h2>Arbitration Agreement</h2>" + agree(), "other_title"),
])
def test_unsafe_content_that_appears_while_waiting_refuses(page, after, code):  # noqa: F811
    view, target = fixture(page, after)
    refused(page, view, target, code)


@pytest.mark.parametrize("body,code", [("<input type=password>", "control_present"), ("<custom-viewer></custom-viewer>", "custom_element")])
def test_unsafe_content_already_there_is_not_waited_away(page, body, code):  # noqa: F811
    view, target = fixture(page, READY, body=body, later="dlg.querySelector('input,custom-viewer')?.remove();", delay=600)
    refused(page, view, target, code)


def test_an_agree_button_that_would_submit_a_form_is_refused(page):  # noqa: F811
    view, target = fixture(page, "<h2>Terms and Conditions</h2>" + agree("submit", 'form="app"'))
    refused(page, view, target, "agree_in_form")
