"""Deterministic phase admission plans; durable ownership stays in execution.store.

Plans are advisory snapshots. The coordinator must reserve capacity and recheck
canonical eligibility atomically before launching any selected work.
"""

import math
import time


MEMORY_LIMIT_MB = 8192
HOST_HEADROOM_MB = 4096
IDLE_MEMORY_MB = 128
PHASE_MEMORY_MB = {'full': 4096, 'prepare': 2048, 'documents': 4096, 'apply': 4096}
_ACTIVE = {'claimed', 'running', 'waiting', 'paused', 'awaiting_acceptance', 'orphaned', 'reconciliation_required'}
_PRIORITY = {'discovery': 0, 'prepare': 1, 'full': 1, 'documents': 2, 'apply': 3}
_THROUGH = {'scrape': {'discovery', 'prepare', 'full'},
            'tailor': {'discovery', 'prepare', 'documents', 'full'},
            'apply': set(_PRIORITY)}


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f'{name} must be an integer at least {minimum}')
    return value


def layouts(mode, replicas=1) -> list[dict]:
    """Describe the bounded logical slots inside each supervised group.

    Args:
        mode: single, multi-container, multi-phase or hybrid.
        replicas: One for single/multi-phase; one or two for the other modes.

    Returns:
        Stable group keys and phase slot descriptors. Discovery shares prepare's
        slot, or the whole-agent slot in an end-to-end layout.

    Raises:
        ValueError: Mode or replica count is incompatible.
    """
    if mode not in {'single', 'multi-container', 'multi-phase', 'hybrid'}:
        raise ValueError('Unknown execution mode')
    _integer(replicas, 'replicas', 1)
    if replicas > 2 or (mode in {'single', 'multi-phase'} and replicas != 1):
        raise ValueError('Replica count is incompatible with execution mode')
    result = []
    for index in range(replicas):
        if mode in {'single', 'multi-container'}:
            slots = [{'key': 'full', 'kinds': ['full', 'discovery'], 'cost_mb': 4096}]
        else:
            slots = [{'key': 'prepare', 'kinds': ['prepare', 'discovery'], 'cost_mb': 2048},
                     {'key': 'documents', 'kinds': ['documents'], 'cost_mb': 4096},
                     {'key': 'apply', 'kinds': ['apply'], 'cost_mb': 4096}]
        result.append({'key': f'group-{index + 1}', 'slots': slots})
    return result


def _time(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('Task time must be finite epoch seconds')
    return value


def plan_dispatch(mode, replicas, tasks, groups, *, through='apply', mem_available_mb,
                  now=None, last_company_id=None) -> dict:
    """Plan bounded phase dispatch without changing tasks or releasing capacity.

    Args:
        mode: Approved execution layout name.
        replicas: Number of supervised logical groups.
        tasks: Current task dictionaries. Pending tasks require ready=True from
            accepted dependency validation. Active tasks supply group_key (or a
            group_id present in groups). Failed and succeeded tasks consume no
            buffer slots; orphaned and paused work retains capacity.
        groups: Runtime dictionaries with group_key, id, state, reserved_mb and
            optional capacity_pending. Include other managed groups too so their
            reservations count against the global eight-GiB budget.
        through: scrape, tailor or apply; unused downstream buffers are omitted.
        mem_available_mb: Current host MemAvailable in MiB. New cap growth never
            exceeds this value minus four GiB, even before children allocate it.
        now: Optional deterministic epoch seconds for aging.
        last_company_id: Optional previous company-admission cursor. Ties rotate
            through companies before admitting another opening of one company.

    Returns:
        Dispatch records, desired group caps, blocked reasons and the updated
        company cursor. Desired shrink caps release no capacity in this plan;
        only the actual supplied reservations fund additional growth.

    Raises:
        ValueError: An input is malformed or an active task has no known group.
    """
    layout = layouts(mode, replicas)
    if through not in _THROUGH:
        raise ValueError('Unknown final phase')
    available = _integer(mem_available_mb, 'mem_available_mb')
    current_time = _time(time.time() if now is None else now)
    slots = {group['key']: group['slots'] for group in layout}
    supplied, group_ids = {}, {}
    for original in groups:
        group = dict(original)
        key = group.get('group_key', group.get('key'))
        if not isinstance(key, str) or not key or key in supplied:
            raise ValueError('Runtime groups require unique stable group keys')
        _integer(group.get('reserved_mb'), 'reserved_mb')
        supplied[key] = group
        if group.get('id') is not None:
            if group['id'] in group_ids:
                raise ValueError('Runtime group IDs must be unique')
            group_ids[group['id']] = key
    reservations = sum(group['reserved_mb'] for group in supplied.values())
    active_cost = {key: 0 for key in slots}
    occupied, active_jobs = set(), set()
    all_tasks, ids = [], set()
    for original in tasks:
        task = dict(original)
        if task.get('id') is None or task['id'] in ids or task.get('kind') not in _PRIORITY:
            raise ValueError('Tasks need unique identities and supported phase kinds')
        ids.add(task['id'])
        task['_created'] = _time(task.get('created_at', current_time))
        if task.get('state') in _ACTIVE:
            key = task.get('group_key') or group_ids.get(task.get('group_id'))
            if key not in supplied:
                raise ValueError('Active task has no known reserved runtime group')
            if task.get('job_id') is not None:
                active_jobs.add(task['job_id'])
            if key in slots:
                slot = next((item for item in slots[key] if task['kind'] in item['kinds']), None)
                if slot is None or (key, slot['key']) in occupied:
                    raise ValueError('Active tasks violate their logical group layout')
                occupied.add((key, slot['key']))
                active_cost[key] += slot['cost_mb']
        all_tasks.append(task)
    # Detect ledger/runtime disagreement before selecting work, rather than
    # lowering a live cap or treating a missing reservation as free capacity.
    for key, cost in active_cost.items():
        if cost > supplied.get(key, {}).get('reserved_mb', 0):
            raise ValueError('Active phase cost exceeds its durable reservation')
    targets = {key: max(IDLE_MEMORY_MB, active_cost[key]) for key in slots if key in supplied}
    buffer_counts = {'documents': 0, 'apply': 0}
    if mode in {'multi-phase', 'hybrid'}:
        for task in all_tasks:
            kind, state = task['kind'], task.get('state')
            if state == 'pending' and task.get('ready') is True and kind in buffer_counts:
                buffer_counts[kind] += 1
            if state in _ACTIVE and kind == 'prepare':
                buffer_counts['documents'] += 1
            if state in _ACTIVE and kind == 'documents':
                buffer_counts['apply'] += 1
    capacities = {phase: sum(any(slot['key'] == phase for slot in group['slots']) for group in layout) * 2
                  for phase in ('documents', 'apply')}
    candidates = [task for task in all_tasks if task.get('state') == 'pending']
    companies = sorted({str(task['company_id']) for task in candidates if task.get('company_id') is not None})
    cursor = str(last_company_id) if last_company_id is not None else None
    selected, blocked = [], []
    growth_used = 0
    planned_caps = {key: group['reserved_mb'] for key, group in supplied.items()}
    while candidates:
        order = companies
        if cursor in companies:
            start = companies.index(cursor) + 1
            order = companies[start:] + companies[:start]
        rank = {company: index for index, company in enumerate(order)}
        def priority(task):
            """Order work by starvation age, downstream progress and company turn."""
            aged = current_time - task['_created'] >= 300
            return (-int(aged), -_PRIORITY[task['kind']], rank.get(str(task.get('company_id')), len(rank)),
                    task['_created'], str(task['id']))
        task = min(candidates, key=priority)
        candidates.remove(task)
        kind = task['kind']
        reason = None
        if task.get('ready') is not True:
            reason = 'prerequisites'
        elif kind not in _THROUGH[through]:
            reason = 'final_phase'
        elif task.get('job_id') is not None and task['job_id'] in active_jobs:
            reason = 'opening_owned'
        downstream = {'prepare': 'documents', 'documents': 'apply'}.get(kind)
        if (reason is None and mode in {'multi-phase', 'hybrid'} and downstream in _THROUGH[through]
                and buffer_counts[downstream] >= capacities[downstream]):
            reason = 'backpressure'
        eligible = []
        if reason is None:
            for key, descriptors in slots.items():
                group = supplied.get(key)
                if group is None or group.get('state') != 'running' or group.get('capacity_pending'):
                    continue
                slot = next((item for item in descriptors if kind in item['kinds']), None)
                if slot is None or (key, slot['key']) in occupied:
                    continue
                cost = active_cost[key] + slot['cost_mb']
                cap = max(IDLE_MEMORY_MB, cost)
                growth = max(0, cap - planned_caps[key])
                if reservations + growth_used + growth > MEMORY_LIMIT_MB:
                    continue
                if growth_used + growth > max(0, available - HOST_HEADROOM_MB):
                    continue
                eligible.append((growth, active_cost[key], key, slot, cap))
            if not eligible:
                reason = 'slot_or_memory'
        if reason is not None:
            blocked.append({'task_id': task['id'], 'reason': reason})
            continue
        growth, _, key, slot, cap = min(eligible, key=lambda value: value[:3])
        selected.append({'task_id': task['id'], 'group_key': key, 'slot': slot['key'], 'memory_mb': cap})
        occupied.add((key, slot['key']))
        active_cost[key] += slot['cost_mb']
        targets[key] = cap
        planned_caps[key] = max(planned_caps[key], cap)
        growth_used += growth
        if task.get('job_id') is not None:
            active_jobs.add(task['job_id'])
        if kind in buffer_counts:
            buffer_counts[kind] = max(0, buffer_counts[kind] - 1)
        if downstream in buffer_counts:
            buffer_counts[downstream] += 1
        if task.get('company_id') is not None:
            last_company_id, cursor = task['company_id'], str(task['company_id'])
    return {'dispatch': selected, 'memory_mb': targets, 'blocked': blocked,
            'last_company_id': last_company_id}
