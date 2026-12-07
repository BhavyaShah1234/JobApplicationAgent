"""Search filters and job alerts do not become applicant questions or hide a real application."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.filling import discovery
from jobagent.steps import apply
from jobagent.tools import forms, portal_agent


@pytest.fixture
def page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser.new_page()
        finally:
            browser.close()


UTILITY = '''<form role=search><input name=q placeholder=Keyword>
  <a role=button aria-expanded=false aria-controls=filters>Show More Options</a>
  <div id=filters hidden><select aria-label=Department><option>Engineering</option></select></div>
  <button>SEARCH JOBS</button></form>
  <form><label>Alert frequency<input type=number required></label><button>Create Alert</button></form>'''


def test_readers_and_hidden_inventory_share_the_same_application_scope(page):
    page.set_content(UTILITY + '<h1>Apply</h1><form><label>First name<input required></label><button>Submit Application</button></form>')
    view = forms.read_page(page)
    assert [f.label for f in view.fields] == ['First name']
    assert view.coverage.complete
    assert [f['label'] for f in page.evaluate(discovery.INVENTORY)] == ['First name']
    auth = page.evaluate(portal_agent.SNAPSHOT_JS)
    assert not any(item['label'] in ('Keyword', 'SEARCH JOBS', 'Create Alert', 'Alert frequency') for item in auth['items'])


def test_a_search_role_never_hides_a_form_with_an_application_action(page):
    page.set_content('<form role=search><label>Your name<input required></label><button>Apply</button></form>')
    view = forms.read_page(page)
    assert [f.label for f in view.fields] == ['Your name']
    assert view.coverage.complete


def test_a_real_collapsed_application_section_remains_a_coverage_blocker(page):
    page.set_content(UTILITY + '<button type=button aria-expanded=false aria-controls=work>Work experience</button>'
                     '<div id=work hidden><input placeholder=Employer required></div>')
    view = forms.read_page(page)
    assert not view.coverage.complete and view.coverage.collapsed == ['Work experience']


@pytest.mark.parametrize('opener,closer,action', [
    ('<form method=post action="/talentcommunity/subscribe/">', '</form>', '<input type=submit value="Email jobs to me">'),
    ('<div class=savesearch>', '</div>', '<a class=savesearch-link href="#">Email jobs to me</a>'),
])
def test_email_jobs_frequency_is_not_a_candidate_question(page, opener, closer, action):
    page.set_content(opener +
                     '<label>Select how often (in days) to receive an alert:<input type=number required value=7></label>'
                     + action + closer +
                     '<form><label>First name<input required></label><button>Submit Application</button></form>')
    view = forms.read_page(page)
    assert [f.label for f in view.fields] == ['First name']
    assert [f['label'] for f in page.evaluate(discovery.INVENTORY)] == ['First name']
    auth = page.evaluate(portal_agent.SNAPSHOT_JS)
    assert not any('receive an alert' in item['label'] for item in auth['items'])


@pytest.mark.parametrize('candidate', [
    '<label>Employer<input required></label>',
    '<label>Resume<input type=file></label>',
    '<label>Password<input type=password></label>',
    '<button>Submit Application</button>',
])
@pytest.mark.parametrize('opener,closer', [('<form>', '</form>'), ('<div class=savesearch>', '</div>')])
def test_email_jobs_caption_does_not_hide_an_application_form(page, candidate, opener, closer):
    page.set_content(opener + '<label>Contact email<input type=email required></label>'
                     '<a href="#">Email jobs to me</a>' + candidate + closer)
    assert forms.read_page(page).fields


@pytest.mark.parametrize('menu_role,footer', [('link', False), ('menuitem', False), ('menuitem', True)])
def test_fieldless_public_application_chooser_keeps_client_navigation_state(page, menu_role, footer):
    source = 'https://jobs.example.test/job/123/'
    target = 'https://jobs.example.test/application/123/'
    requests = []
    def route(request):
        requests.append(request.request.url)
        html = UTILITY + '''<div class=savesearch>
          <label>Select how often (in days) to receive an alert:<input type=number required value=7></label>
          <a class=savesearch-link href="#">Email jobs to me</a></div><h1>Software Engineer</h1>
          <a hidden href="/talentcommunity/apply/123/">Apply now »</a>
          <div class=dropdown><button aria-haspopup=true aria-expanded=false href="/talentcommunity/apply/123/"
            onclick="this.setAttribute('aria-expanded','true');document.getElementById('options').hidden=false">Apply now</button>
          <div id=options class=dropdown-menu hidden><a role="''' + menu_role + '''" href="#" onclick="event.preventDefault();location.href='/application/123/'">Apply Now</a></div></div>'''
        if footer:
            html += '''<div class=dropdown><button aria-haspopup=true aria-expanded=false href="/talentcommunity/apply/123/"
              onclick="document.getElementById('options').hidden=true;this.setAttribute('aria-expanded','true');document.getElementById('footer-options').hidden=false">Apply now</button>
              <div id=footer-options class=dropdown-menu hidden><a role=menuitem href="#"
                onclick="event.preventDefault();location.href='/application/123/'">Apply Now</a></div></div>'''
        if request.request.url == target:
            html = '<h1>Application</h1><form><input placeholder=Name><input type=email placeholder=Email><input type=tel placeholder=Phone><button>Submit Application</button></form>'
        request.fulfill(status=200, content_type='text/html', body=html)
    page.route('https://jobs.example.test/**', route)
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 10))
    view = apply._start(page, source, lambda url: None, log=lambda message: None)
    assert len(view.fields) == 3 and page.url == target
    assert requests == [source, target]  # no direct navigation to a menu's inert fallback


# --- S31-L01 (actual DOM): a footer locale selector is site navigation, not an application question -----------------------
# Captured 2026-12-07 from the public Samsara role page (public-dom-host-02/job-4-controls.json): SELECT aria-label "Select region"
# inside DIV.footer-locale-selector under FOOTER#site-footer, NO form owner, language (region codes) options. The earlier
# speculative "privacy/consent widget" shortcut did not match this page (no consent marker) and could hide real consent
# controls, so it was DROPPED together with its widget fixtures (they asserted a consent-named wrapper hides a select);
# those wrappers are now application controls again and are covered by the negatives below.
LOCALE_OPTIONS = ['English (CA)', 'Français (CA)', 'Deutsch (DE,AT,CH)', 'Français (FR)', 'Español (MX)',
                  'Nederlands (NL,BE,LU)', 'English (UK)', 'English (US)']


def locale_select(options=LOCALE_OPTIONS, attrs='aria-label="Select region"'):
    return f'<select id="v-0-0-0-0-68" {attrs}>' + ''.join(f'<option>{o}</option>' for o in options) + '</select>'


SAMSARA_FOOTER = ('<main><div><h1>Software Engineer II - Remote - US</h1><button onclick="window.opened=1">Apply Now</button></div>'
                  '<footer id="site-footer" class="footer-redesign"><div class="footer-mobile"><div class="footer-mobile__meta">'
                  '<div class="btn btn--select btn--dark footer-locale-selector">' + locale_select() + '</div></div></div></footer></main>')


def test_actual_samsara_footer_locale_select_is_not_a_field_and_apply_opens(page):
    page.set_content(SAMSARA_FOOTER)
    view = forms.read_page(page)
    assert view.fields == []
    assert forms.click_open_application(page, view, apply.START[1]) == 'Apply Now'
    assert page.evaluate('window.opened') == 1
    assert page.evaluate(discovery.INVENTORY) == []


def test_footer_locale_exclusion_is_structural_not_class_or_caption_based(page):
    # no employer class/id, a different caption, role=contentinfo instead of FOOTER, locale-code options
    page.set_content('<h1>Posting</h1><button onclick="window.opened=1">Apply Now</button><div role=contentinfo>'
                     + locale_select(['en-US', 'fr-CA', 'de-DE', 'ja-JP'], 'aria-label="Choose your market"') + '</div>')
    view = forms.read_page(page)
    assert view.fields == []
    assert forms.click_open_application(page, view, apply.START[1]) == 'Apply Now'


def test_a_caption_that_merely_says_region_or_language_is_not_enough(page):
    page.set_content('<footer>' + locale_select(['Remote', 'Hybrid', 'On-site'], 'aria-label="Select region"') + '</footer>'
                     '<footer>' + locale_select(['Yes', 'No', 'Maybe'], 'aria-label="Language"') + '</footer>')
    assert len(forms.read_page(page).fields) == 2


def test_the_same_locale_select_outside_a_footer_is_not_hidden(page):
    page.set_content('<main>' + locale_select() + '</main>')
    assert [f.kind for f in forms.read_page(page).fields] == ['select']


def test_required_or_form_owned_footer_locale_control_stays_a_field(page):
    page.set_content('<footer>' + locale_select(attrs='aria-label="Region" required') + '</footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Region']
    page.set_content('<footer><form>' + locale_select(attrs='aria-label="Office region"') + '</form></footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Office region']
    page.set_content('<form id=apply></form><footer>' + locale_select(attrs='aria-label="Office region" form=apply') + '</footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Office region']
    page.set_content('<footer>' + locale_select(attrs='aria-label="Region" aria-required="true"') + '</footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Region']


def test_applicant_preferred_language_select_in_a_footer_stays_a_field(page):
    page.set_content('<footer><label>Preferred language<select><option>English (US)</option><option>Español (MX)</option>'
                     '<option>Français (FR)</option></select></label></footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Preferred language']


def test_footer_application_control_with_non_language_options_stays_a_field(page):
    page.set_content('<footer><label>Office<select><option>Phoenix</option><option>Austin</option><option>Remote</option></select></label></footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['Office']


def test_real_application_form_beside_a_footer_locale_select_keeps_only_the_real_fields(page):
    page.set_content('<form><label>First name<input required></label><button>Submit Application</button></form>'
                     '<footer>' + locale_select() + '</footer>')
    assert [f.label for f in forms.read_page(page).fields] == ['First name']


def test_genuine_one_field_application_never_has_its_final_apply_clicked(page):
    page.set_content('<form onsubmit="window.sent=1;return false"><label>Preferred office<select required><option>A</option>'
                     '<option>B</option></select></label><button>Apply</button></form><footer>' + locale_select() + '</footer>')
    view = forms.read_page(page)
    assert [f.label for f in view.fields] == ['Preferred office']
    assert forms.click_open_application(page, view, apply.START[2]) is None
    assert page.evaluate('window.sent') is None


def test_page_wide_form_owning_a_footer_locale_select_keeps_it_as_a_field(page):
    # Previously asserted the select was dropped under the dropped consent shortcut. A form owner is application scope and is
    # preserved by design; an unowned footer locale picker (above) is the case being excluded.
    page.set_content('<form id=aspnetForm><h1>Software Engineer II</h1><label>First name<input required></label><button>Submit Application</button>'
                     '<footer>' + locale_select() + '</footer></form>')
    assert [f.label for f in forms.read_page(page).fields] == ['First name', 'Select region'] or sorted(f.label for f in forms.read_page(page).fields) == ['First name', 'Select region']


# --- consent controls are never hidden merely because of a class/id containing "consent" --------------------------------
CONSENT_FORMS = [
    '<form><div class="consent"><label><input type=checkbox required> I consent to Example processing my data</label></div>'
    '<label>First name<input required></label><button>Submit Application</button></form>',
    '<form><div id="gdpr-consent"><div role=checkbox aria-required=true aria-checked=false tabindex=0>I consent to the privacy notice</div></div>'
    '<label>First name<input required></label><button>Submit Application</button></form>',
    '<form><fieldset class="privacy-consent"><legend>Privacy notice *</legend><label><input type=checkbox> I have read the notice</label></fieldset>'
    '<label>First name<input required></label><button>Submit Application</button></form>',
]


@pytest.mark.parametrize('html', CONSENT_FORMS)
def test_a_consent_acknowledgement_inside_the_application_form_stays_a_field(page, html):
    page.set_content(html)
    fields = forms.read_page(page).fields
    assert any(f.kind in ('checkbox', 'radio', 'checkboxes') for f in fields) or any(
        'consent' in (f.label or '').lower() or 'notice' in (f.label or '').lower() for f in fields)


@pytest.mark.parametrize('wrapper', ['<div id="consent-manager">%s</div>', '<div class="cookie-consent-wrap">%s</div>',
                                     '<div role=dialog aria-label="Privacy preferences">%s</div>'])
def test_consent_named_wrapper_around_a_select_is_not_hidden_by_name(page, wrapper):
    page.set_content(wrapper % locale_select(['Choose', 'EU', 'US']))
    assert any(f.kind == 'select' for f in forms.read_page(page).fields)


def test_required_select_in_a_consent_wrapper_stays_a_field(page):
    page.set_content('<form><div class="cookie-consent-wrap"><label>Region<select required><option>EU</option><option>US</option></select></label></div>'
                     '<button>Submit Application</button></form>')
    assert [f.label for f in forms.read_page(page).fields] == ['Region']
