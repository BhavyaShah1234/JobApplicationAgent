"""Independent adversarial transaction checks for the off-default Oracle writer."""
from test_oracle_record_writer import browser, portal, run  # noqa: F401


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
