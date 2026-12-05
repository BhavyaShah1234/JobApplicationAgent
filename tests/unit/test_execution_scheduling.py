"""Pure phase scheduling preserves real cap, ownership and buffer constraints."""

from copy import deepcopy

import pytest

from jobagent.execution import scheduling as S


def group(key='group-1', cap=128, **values):
    return {'id': key, 'group_key': key, 'state': 'running', 'reserved_mb': cap, **values}


def task(identifier, kind='prepare', **values):
    return {'id': identifier, 'kind': kind, 'job_id': identifier, 'company_id': 1,
            'state': 'pending', 'ready': True, 'created_at': 1000, **values}


def plan(tasks, groups=None, *, mode='multi-phase', replicas=1, **values):
    return S.plan_dispatch(mode, replicas, tasks, groups or [group()],
                           now=1100, mem_available_mb=20000, **values)


@pytest.mark.parametrize('mode,replicas,slot_count', [('single', 1, 1), ('multi-container', 2, 1),
                                                    ('multi-phase', 1, 3), ('hybrid', 2, 3)])
def test_layouts_match_approved_pool_shapes(mode, replicas, slot_count):
    result = S.layouts(mode, replicas)
    assert len(result) == replicas
    assert all(len(item['slots']) == slot_count for item in result)
    assert all(sum('discovery' in slot['kinds'] for slot in item['slots']) == 1 for item in result)
    result[0]['slots'][0]['kinds'].append('bad')
    assert all('bad' not in slot['kinds'] for item in S.layouts(mode, replicas) for slot in item['slots'])


@pytest.mark.parametrize('mode,replicas', [('wrong', 1), ('single', 2), ('multi-phase', 2),
                                         ('hybrid', 3), ('hybrid', True), ('hybrid', 0)])
def test_invalid_layout_never_falls_back_to_single(mode, replicas):
    with pytest.raises(ValueError):
        S.layouts(mode, replicas)


def test_multicontainer_parallel_openings_take_different_full_groups():
    tasks = [task(1, 'full'), task(2, 'full'), task(3, 'full')]
    result = plan(tasks, [group(), group('group-2')], mode='multi-container', replicas=2)
    assert [item['task_id'] for item in result['dispatch']] == [1, 2]
    assert {item['group_key'] for item in result['dispatch']} == {'group-1', 'group-2'}
    assert sum(result['memory_mb'].values()) == 8192
    assert result['blocked'] == [{'task_id': 3, 'reason': 'slot_or_memory'}]


def test_multiphase_overlaps_different_openings_and_downstream_has_priority():
    result = plan([task(1), task(2, 'documents'), task(3, 'apply')])
    assert [item['task_id'] for item in result['dispatch']] == [3, 2]
    assert result['memory_mb']['group-1'] == 8192
    assert result['blocked'] == [{'task_id': 1, 'reason': 'slot_or_memory'}]


def test_hybrid_assigns_shared_ready_work_across_two_phase_groups():
    result = plan([task(1), task(2), task(3)], [group(), group('group-2')], mode='hybrid', replicas=2)
    assert [item['task_id'] for item in result['dispatch']] == [1, 2]
    assert {item['group_key'] for item in result['dispatch']} == {'group-1', 'group-2'}
    assert result['memory_mb'] == {'group-1': 2048, 'group-2': 2048}


def test_ready_is_explicit_and_same_opening_never_runs_twice():
    missing = task('not-ready')
    del missing['ready']
    result = plan([missing, task(1, 'apply'), task('same', 'documents', job_id=1)])
    assert [item['task_id'] for item in result['dispatch']] == [1]
    assert {'task_id': 'not-ready', 'reason': 'prerequisites'} in result['blocked']
    assert {'task_id': 'same', 'reason': 'opening_owned'} in result['blocked']


@pytest.mark.parametrize('state', ['running', 'claimed', 'paused', 'waiting', 'orphaned', 'reconciliation_required', 'awaiting_acceptance'])
def test_paused_orphaned_and_unaccepted_work_keeps_slot_and_memory(state):
    active = task(1, 'apply', state=state, group_key='group-1')
    result = plan([active, task(2, 'apply'), task(3)], [group(cap=4096)])
    assert [item['task_id'] for item in result['dispatch']] == [3]
    assert result['memory_mb']['group-1'] == 6144
    assert {'task_id': 2, 'reason': 'slot_or_memory'} in result['blocked']


def test_phase_backpressure_reserves_inflight_producer_output():
    active = task(1, state='running', group_key='group-1')
    waiting = task(2, 'documents')
    # The second logical prepare slot cannot produce a third waiting packet.
    result = plan([active, waiting, task(3)], [group(cap=2048), group('group-2')],
                  mode='hybrid', replicas=2)
    # Two hybrid document slots permit four waiting/inflight packets, so this is safe.
    assert 3 in [item['task_id'] for item in result['dispatch']]
    crowded = [task(10 + i, 'documents') for i in range(4)]
    # Hold document slots to avoid draining the buffer during this tick.
    producers = [task(30, 'documents', state='paused', group_key='group-1'),
                 task(31, 'documents', state='paused', group_key='group-2')]
    result = plan(crowded + producers + [task(40)], [group(cap=4096), group('group-2', 4096)], mode='hybrid', replicas=2)
    assert {'task_id': 40, 'reason': 'backpressure'} in result['blocked']


def test_document_production_stops_at_full_application_buffer():
    tasks = [task(1, 'apply', state='paused', group_key='group-1'),
             task(2, 'apply'), task(3, 'apply'), task(4, 'documents')]
    result = plan(tasks, [group(cap=4096)])
    assert {'task_id': 4, 'reason': 'backpressure'} in result['blocked']
    assert result['dispatch'] == []


def test_selecting_downstream_consumer_frees_buffer_for_producer_in_same_plan():
    result = plan([task(1, 'apply'), task(2, 'apply'), task(3, 'documents')])
    assert [item['task_id'] for item in result['dispatch']] == [1, 3]


def test_failed_and_completed_do_not_consume_buffer_or_slots():
    result = plan([task(1, 'apply', state='failed'), task(2, 'apply', state='succeeded'),
                   task(3, 'documents')])
    assert [item['task_id'] for item in result['dispatch']] == [3]


def test_final_phase_does_not_reserve_unused_downstream_buffer():
    stopped_apps = [task(1, 'apply'), task(2, 'apply')]
    tailored = plan(stopped_apps + [task(3, 'documents')], through='tailor')
    assert [item['task_id'] for item in tailored['dispatch']] == [3]
    assert all(item['reason'] == 'final_phase' for item in tailored['blocked'])
    scraped = plan([task(1, 'documents'), task(2, 'documents'), task(3)], through='scrape')
    assert [item['task_id'] for item in scraped['dispatch']] == [3]


def test_discovery_shares_prepare_slot_without_creating_document_buffer_reservation():
    result = plan([task(1, 'discovery', job_id=None), task(2)])
    assert [item['task_id'] for item in result['dispatch']] == [2]
    assert result['blocked'] == [{'task_id': 1, 'reason': 'slot_or_memory'}]


def test_cap_shrink_cannot_fund_new_growth_before_actual_acknowledgment():
    tasks = [task(1, 'full')]
    result = plan(tasks, [group(cap=128), group('other-execution', cap=8192)], mode='single')
    assert result['dispatch'] == []
    assert result['memory_mb']['group-1'] == 128
    # An idle 8-GiB cap may be lowered, but the second group's new cap cannot use
    # that desired shrink until its acknowledged reservation is actually lower.
    result = plan([task(1, 'full')], [group(cap=8192), group('group-2')], mode='multi-container', replicas=2)
    assert result['dispatch'] == []


def test_headroom_growth_is_cumulative_not_credited_before_live_allocation():
    groups = [group(), group('group-2')]
    tasks = [task(1, 'full'), task(2, 'full')]
    result = S.plan_dispatch('multi-container', 2, tasks, groups, mem_available_mb=8192, now=1100)
    assert len(result['dispatch']) == 1
    assert result['memory_mb'] == {'group-1': 4096, 'group-2': 128}
    result = S.plan_dispatch('single', 1, [task(1, 'full')], [group(cap=4096)], mem_available_mb=2048, now=1100)
    assert len(result['dispatch']) == 1  # Reusing reserved capacity needs no growth.
    result = S.plan_dispatch('single', 1, [task(1, 'full')], [group()], mem_available_mb=4096, now=1100)
    assert result['dispatch'] == []


def test_pending_resize_and_nonrunning_groups_never_dispatch():
    for group_state in [group(capacity_pending=1), group(state='reserved'), group(state='stopping')]:
        assert plan([task(1)], [group_state])['dispatch'] == []


def test_aging_prevents_permanent_upstream_starvation_and_company_ties_rotate():
    aged = plan([task(1, created_at=100), task(2, 'apply', created_at=1000)])
    assert aged['dispatch'][0]['task_id'] == 1
    result = plan([task(1, 'full', company_id=1), task(2, 'full', company_id=1),
                   task(3, 'full', company_id=2)], [group(), group('group-2')], mode='multi-container', replicas=2)
    assert [item['task_id'] for item in result['dispatch']] == [1, 3]
    assert result['last_company_id'] == 2
    result = plan([task(1, 'full', company_id=1), task(2, 'full', company_id=2)], mode='single', last_company_id=1)
    assert result['dispatch'][0]['task_id'] == 2


def test_deterministic_plans_do_not_mutate_input_rows():
    tasks, groups = [task(1), task(2, 'apply')], [group()]
    before = deepcopy((tasks, groups))
    result = plan(tasks, groups)
    assert result == plan(list(reversed(tasks)), groups)
    assert (tasks, groups) == before


@pytest.mark.parametrize('bad', [True, -1, 1.2])
def test_invalid_memory_observation_fails_closed(bad):
    with pytest.raises(ValueError):
        S.plan_dispatch('single', 1, [], [group()], mem_available_mb=bad)


def test_malformed_ownership_and_underreservation_fail_closed():
    with pytest.raises(ValueError, match='known'):
        plan([task(1, state='running', group_key='unknown')])
    with pytest.raises(ValueError, match='reservation'):
        plan([task(1, state='running', group_key='group-1')])
    with pytest.raises(ValueError, match='layout'):
        plan([task(1, state='running', group_key='group-1'), task(2, state='running', group_key='group-1')], [group(cap=4096)])
