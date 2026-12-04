"""Independent adversarial transaction checks for the off-default Oracle writer."""
import pytest
from test_oracle_record_writer import GOOD, browser, facts, portal, run, STUDIES  # noqa: F401


def append_script(html, script):
    return html + '<script>' + script + '</script>'


def test_transaction_guard_disappearance_stops_before_save(run):
    html = append_script(portal(), """
    document.addEventListener('input', e => {
      if (e.target.name === 'major') delete window.__jobagentWriteGuard;
    });
    """)
    result, page = run(html)
    assert page.evaluate('counts.save') == 0, result
    assert result['state'] not in ('saved_ui_verified', 'saved_reopen_matched_editor_open'), result


def test_submission_attempt_from_local_save_cannot_return_verified_success(run):
    html = append_script(portal(), """
    document.addEventListener('click', e => {
      if (e.target.matches('.save-btn')) e.target.closest('form').requestSubmit();
    }, true);
    """)
    result, _ = run(html)
    assert result['submit_attempts'], result
    assert result['state'] not in ('saved_ui_verified', 'saved_reopen_matched_editor_open'), result


def test_replaced_card_identity_stops_remaining_field_changes(run):
    html = append_script(portal(), """
    window.afterCardReplacement = [];
    document.addEventListener('change', e => {
      if (e.target.name === 'educationalEstablishment' && !window.replacedCard) {
        const card = document.querySelector('article.apply-flow-profile-item-tile--active');
        card.replaceWith(card.cloneNode(true)); window.replacedCard = true;
      } else if (window.replacedCard) window.afterCardReplacement.push(e.target.name || e.target.id);
    });
    document.addEventListener('input', e => {
      if (window.replacedCard) window.afterCardReplacement.push(e.target.name || e.target.id);
    });
    """)
    result, page = run(html)
    assert page.evaluate('window.replacedCard'), 'fixture must actually replace the card'
    assert page.evaluate('window.afterCardReplacement') == [], result
    assert result['presses']['save'] == 0, result


def test_a_radio_that_replaces_its_buttons_after_selection_is_rebound_before_reporting_failure(run):
    old = "if(pill){pill.closest('ul').querySelectorAll('button').forEach(b=>b.setAttribute('aria-checked',String(b===pill)));return;}"
    new = """if(pill){
      const group=pill.closest('ul'), index=[...group.querySelectorAll('button')].indexOf(pill);
      const replacement=group.cloneNode(true); group.replaceWith(replacement);
      replacement.querySelectorAll('button').forEach((b,i)=>b.setAttribute('aria-checked',String(i===index)));
      return;
    }"""
    html = portal()
    assert old in html
    result, page = run(html.replace(old, new))
    assert result['state'] == 'saved_reopen_matched_editor_open', result
    assert result['presses']['save'] == 1 and result['ui_readback'] == 'matched_on_reopen', result
    assert page.evaluate("model['tile-e0'].latest") == 'Yes'


def test_a_radio_that_updates_checked_state_asynchronously_is_not_clicked_again(run):
    old = "if(pill){pill.closest('ul').querySelectorAll('button').forEach(b=>b.setAttribute('aria-checked',String(b===pill)));return;}"
    new = """if(pill){
      setTimeout(()=>pill.closest('ul').querySelectorAll('button').forEach(b=>b.setAttribute('aria-checked',String(b===pill))),120);
      return;
    }"""
    html = portal()
    assert old in html
    result, _ = run(html.replace(old, new))
    assert result['state'] == 'saved_reopen_matched_editor_open', result
    assert result['presses']['save'] == 1 and result['ui_readback'] == 'matched_on_reopen', result


BACKEND = 'https://fixture.fa.us2.oraclecloud.com'


def declared(html, api=BACKEND, fa=BACKEND):
    base = ('<base href="/en/sites/s" data-apibaseurl="'+api+'" data-fahosturl="'+fa+
            '" data-vanitybaseurl="https://careers.fixture.test/">')
    return html.replace('<!doctype html>', '<!doctype html>'+base, 1)


def test_only_the_current_declared_separate_backend_can_supply_save_status(run):
    result, _ = run(declared(portal(mode=BACKEND)))
    assert result['backend_origin'] == BACKEND and result['server'] == 'http_2xx', result
    assert result['state'] == 'saved_reopen_matched_editor_open' and result['presses']['save'] == 1, result


def test_another_oracle_tenant_is_unknown_even_with_a_valid_declaration(run):
    result, _ = run(declared(portal(mode='https://other.fa.us2.oraclecloud.com')))
    assert result['backend_origin'] == BACKEND and result['server'] == 'unknown', result
    assert result['state'] == 'save_response_unknown' and result['presses']['edit'] == 1, result


def test_malformed_backend_declaration_refuses_all_actions(run):
    result, _ = run(declared(portal(), fa='https://other.fa.us2.oraclecloud.com'))
    assert result['state'] == 'refused' and result['presses'] == {'edit':0,'save':0,'cancel':0}, result


@pytest.mark.parametrize('when', ['input', 'save'])
def test_changing_the_declared_backend_stops_additional_actions(run, when):
    event = 'input' if when=='input' else 'click'
    condition = "e.target.name==='major'" if when=='input' else "e.target.matches('.save-btn')"
    html = declared(portal(mode=BACKEND))
    html = append_script(html, "document.addEventListener('"+event+"',e=>{if("+condition+") "
        "document.querySelector('base').setAttribute('data-apibaseurl','https://other.fa.us2.oraclecloud.com');},true);")
    result, _ = run(html)
    assert result['state'] == 'backend_changed', result
    assert result['presses']['save'] == (1 if when=='save' else 0), result
    assert result['ui_readback'] != 'matched_on_reopen', result



def test_explicitly_finishing_matching_imported_values_still_normalises_and_saves_once(run):
    result, page = run(portal(models=GOOD), save_matching=True)
    assert result['state']=='saved_reopen_matched_editor_open' and result['ui_readback']=='matched_on_reopen',result
    assert result['presses']=={'edit':2,'save':1,'cancel':0},result
    assert page.evaluate("model['tile-e0']")==GOOD[0]


def test_explicit_save_intent_does_not_supply_missing_record_facts(run):
    source=facts(studies=[{k:v for k,v in row.items() if k!='graduated'} for row in STUDIES])
    result,_=run(portal(),source=source,save_matching=True)
    assert result['state']=='needs_source' and result['presses']=={'edit':0,'save':0,'cancel':0},result
