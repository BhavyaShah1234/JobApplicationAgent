"""SDK validation cycle and audit lifetime: expanded editors, restored empty rows, late data and stale readings.

Offline simulations over the existing fixtures (captured empty-row and year-only summary structure). The component
behaviour on Cancel, Save and Edit is synthetic; none of this is native or live acceptance.
"""
from jobagent.filling.facts import compile_facts
from jobagent.filling.planned import PlannedFiller, read_view
from jobagent.filling.sdk_records import SdkRecords
from test_filling_strategy import world  # noqa: F401
from test_sdk_empty_cleanup import empty_row, run, seed_sources
from test_sdk_records import DEGREES, ROLES, applicant, state
from test_sdk_saved_cards import fill, setup


def one_each():
    return compile_facts(applicant(roles=ROLES[:1], degrees=DEGREES[:1]), '', '2026-12-02')


def run_settled(world, settle_s):
    filler = PlannedFiller(one_each(), lambda questions: {})
    filler.sdk = SdkRecords(timeout_s=6, settle_s=settle_s)
    return filler, filler.fill(world.page, max_rounds=12, advance_pages=False)


def again(world, filler):
    return filler.fill(world.page, max_rounds=12, advance_pages=False)


def expanded_over_empty_row(world, entity):
    """An editor stands where an empty row was; its Cancel restores that row and leaves the validation summary clear."""
    empty_row(world, entity)
    world.page.evaluate(r'''e=>{
      const section=document.querySelector('oc-'+e),row=section.querySelector('[data-fixture-empty]'),list=row.parentElement;
      row.remove();section.querySelector('oc-validation-summary ul').replaceChildren();open(e);
      section.querySelector('[data-test='+e+'-cancel] spl-button').addEventListener('click',()=>list.appendChild(row));
    }''', entity)


def empties(world):
    return [i['empty_entries'] for i in read_view(world.page).sdk]


def test_two_expanded_editors_restore_empty_rows_that_are_removed_although_validation_cleared(world):
    seed_sources(world)
    for entity in ['experience', 'education']:
        expanded_over_empty_row(world, entity)
    filler, result, facts = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert world.page.evaluate('window.emptyDeletes') == ['experience', 'education']
    assert empties(world) == [0, 0]
    assert state(world)['adds']['experience'] == 1 and state(world)['adds']['education'] == 1   # the fixture's own opens
    assert state(world)['saves'] == {'experience': 0, 'education': 0}
    assert not state(world)['sent'] and not state(world)['next']
    rows, blockers = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert rows and not blockers


def test_a_second_expanded_editor_in_the_same_section_is_not_cancelled_even_as_a_new_node(world):
    seed_sources(world)
    expanded_over_empty_row(world, 'experience')
    filler, result, _ = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    cancelled = state(world)['cancelled']
    world.page.evaluate('open("experience")')
    result = again(world, filler)
    assert result['state'] == 'blocked' and any('already cancelled once' in b for b in result['blockers'])
    assert state(world)['cancelled'] == cancelled
    assert world.page.locator('oc-experience-edit-form').count() == 1


def test_a_harmless_new_blank_template_after_cleanup_is_neither_deleted_nor_blocking(world):
    seed_sources(world)
    empty_row(world, 'experience')
    filler, result, _ = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    empty_row(world, 'experience')
    world.page.locator('oc-experience oc-validation-summary ul').evaluate('e=>e.replaceChildren()')
    result = again(world, filler)
    assert result['state'] == 'page_complete', result['blockers']
    assert world.page.evaluate('window.emptyDeletes') == ['experience']
    assert empties(world) == [1, 0]


def test_a_new_invalid_template_outside_the_original_set_blocks_without_another_delete(world):
    seed_sources(world)
    empty_row(world, 'experience')
    filler, result, _ = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    empty_row(world, 'experience')
    result = again(world, filler)
    assert result['state'] == 'blocked' and any('did not converge' in b for b in result['blockers'])
    assert world.page.evaluate('window.emptyDeletes') == ['experience']


def test_data_arriving_on_pointerover_prevents_the_blank_cancel(world):
    seed_sources(world)
    world.page.evaluate(r'''()=>{
      open('experience');
      const form=document.querySelector('oc-experience-edit-form');
      form.querySelector('[data-test=experience-cancel] spl-button').shadowRoot.querySelector('button')
        .addEventListener('pointerover',()=>{control(form.querySelector('spl-autocomplete')).value='Typed just now';},{once:true});
    }''')
    world.page.mouse.move(0, 0)
    _, result, _ = run(world)
    assert result['state'] == 'blocked' and any('cancel was prevented' in b for b in result['blockers']), result['blockers']
    assert state(world)['cancelled'] == 0
    assert world.page.locator('oc-experience-edit-form input').first.input_value() == 'Typed just now'


def test_a_value_arriving_during_the_blank_settle_period_is_never_discarded(world):
    seed_sources(world)
    world.page.evaluate(r'''()=>{
      open('experience');
      const input=control(document.querySelector('oc-experience-edit-form spl-autocomplete'));
      // starts counting at the first form reading, which tags the control
      new MutationObserver((_,observer)=>{observer.disconnect();setTimeout(()=>{input.value='Late prefill';},1000);})
        .observe(input,{attributes:true,attributeFilter:['data-jf']});
    }''')
    _, result = run_settled(world, 2.0)
    assert result['state'] == 'blocked' and any('did not stay empty' in b for b in result['blockers']), result['blockers']
    assert state(world)['cancelled'] == 0
    assert world.page.locator('oc-experience-edit-form input').first.input_value() == 'Late prefill'


def open_education_when_experience_saves(world):
    world.page.evaluate(r'''()=>{
      const native=window.open;let hooked=false;
      window.open=e=>{
        native(e);
        if(e!=='experience'||hooked)return;
        hooked=true;
        document.querySelector('oc-experience-edit-form [data-test=experience-save] spl-button').addEventListener('click',()=>{
          const adds=window.adds.education;native('education');window.adds.education=adds;
        },{once:true});
      };
    }''')


def test_post_save_inspection_waits_for_another_editor_without_a_second_add_or_save(world):
    seed_sources(world)
    world.page.locator('oc-experience-entry').evaluate('e=>e.remove()')
    open_education_when_experience_saves(world)
    _, result, _ = run(world)
    assert result['state'] == 'page_complete', result['blockers']
    assert any(e['event'] == 'sdk_post_save_inspection_deferred' for e in result['events'])
    assert state(world)['adds']['experience'] == state(world)['saves']['experience'] == 1
    assert state(world)['saves']['education'] == 0
    assert world.page.evaluate('window.edits') == {'experience': 1, 'education': 1}


def test_a_deferred_inspection_never_counts_as_verified_when_the_other_editor_stays(world):
    setup(world)                    # no saved degree: the education editor is not eligible for Cancel
    open_education_when_experience_saves(world)
    filler, result, facts = fill(world)
    assert result['state'] == 'blocked'
    assert any(b.startswith('Education') and 'not opened here' in b for b in result['blockers']), result['blockers']
    assert not any('was saved once, but' in b for b in result['blockers'])
    assert any(b.startswith('Experience') and 'cannot be verified' in b for b in result['blockers'])
    assert state(world)['adds']['experience'] == state(world)['saves']['experience'] == 1
    assert world.page.evaluate('window.edits.experience') == 0 and state(world)['cancelled'] == 0
    rows, _ = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert not rows


def test_a_card_observed_absent_loses_its_reading_even_when_the_same_node_and_summary_return(world):
    setup(world)
    filler, result, facts = fill(world)
    assert result['state'] == 'page_complete', result['blockers']
    world.page.evaluate('()=>{const e=document.querySelector("oc-education-entry");window.held=[e,e.parentElement];e.remove();}')
    assert filler.sdk.verify(filler.step, read_view(world.page), facts)
    world.page.evaluate('()=>window.held[1].appendChild(window.held[0])')
    rows, blockers = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert any(b.startswith('Education') for b in blockers)
    assert not [r for r in rows if r['section'].startswith('Education')]
    assert [r for r in rows if r['section'].startswith('Experience')]
    result = again(world, filler)
    assert result['state'] == 'page_complete', result['blockers']
    assert world.page.evaluate('window.edits') == {'experience': 1, 'education': 2}
    assert state(world)['saves'] == {'experience': 1, 'education': 1}


def saved_degree(index, **change):
    degree = DEGREES[index]
    return {'school': degree['school'][0], 'field': degree['field'][0], 'degree': degree['degree'][0],
            'start': ['Aug 2024', 'Jul 2019'][index], 'end': ['May 2026', 'Apr 2023'][index],
            'description': '', 'location': '', **change}


def test_the_first_verified_degree_is_reported_when_the_second_date_audit_fails(world):
    setup(world)
    world.page.evaluate('rows=>rows.forEach(r=>seedSaved("education",r))', [saved_degree(0), saved_degree(1, start='Jan 2019')])
    filler, result, facts = fill(world, degrees=DEGREES)
    assert result['state'] == 'blocked' and any('does not match' in b for b in result['blockers']), result['blockers']
    rows, blockers = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert any(b.startswith('Education') for b in blockers)
    schools = [r['readback'] for r in rows if r['section'].startswith('Education') and r['label'] == 'School']
    assert schools == [DEGREES[0]['school'][0]]
    assert state(world)['saves']['education'] == 0 == state(world)['adds']['education']


def on_education_edit(world, script):
    """Run `script` (with `form`, the opened saved editor) right after the fixture's own Edit handler."""
    world.page.evaluate('r=>seedSaved("education",r)', saved_degree(0))
    world.page.locator('[data-test=education-entry-edit]').evaluate(
        'host=>host.addEventListener("click",()=>{const form=document.querySelector("oc-education-edit-form");'
        + script + '},{once:true})')


def test_saved_editor_values_that_arrive_late_are_awaited_before_the_full_audit(world):
    setup(world)
    on_education_edit(world, r'''
      const inputs=[...form.querySelectorAll('spl-autocomplete,spl-input,spl-date-field')].map(control).filter(Boolean);
      const values=inputs.map(i=>i.value);inputs.forEach(i=>i.value='');
      setTimeout(()=>inputs.forEach((i,n)=>i.value=values[n]),1200);''')
    _, result, _ = fill(world, roles=[])
    assert not any(b.startswith('Education') for b in result['blockers']), result['blockers']
    assert any(e['event'] == 'sdk_card_inspection_verified' and e['section'] == 'sdk:education' for e in result['events'])
    assert state(world)['saves']['education'] == 0 and state(world)['cancelled'] == 1


def test_input_arriving_on_pointerover_prevents_the_audit_cancel(world):
    setup(world)
    on_education_edit(world, r'''
      form.querySelector('[data-test=education-cancel] spl-button').shadowRoot.querySelector('button')
        .addEventListener('pointerover',()=>{control(form.querySelector('spl-textarea')).value='Typed just now';},{once:true});''')
    world.page.mouse.move(0, 0)
    filler, result, facts = fill(world, roles=[])
    assert result['state'] == 'blocked' and any('cancel was prevented' in b for b in result['blockers']), result['blockers']
    assert state(world)['cancelled'] == 0 and state(world)['saves']['education'] == 0
    assert world.page.locator('oc-education-edit-form textarea').input_value() == 'Typed just now'
    rows, _ = filler.sdk.report_rows(filler.step, read_view(world.page), facts, 1)
    assert not [r for r in rows if r['section'].startswith('Education')]
