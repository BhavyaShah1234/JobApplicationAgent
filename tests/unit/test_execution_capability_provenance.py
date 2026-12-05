"""An earlier release's acceptance cannot silently enable a new runtime."""

from jobagent.execution.group import write_private
from jobagent.execution import PROTOCOL, service
from test_execution_coordinator_independent import managed


def test_old_or_different_runtime_acceptance_never_enables_new_code(managed):
    supervisor, _, _, _ = managed
    supervisor.validation = False
    supervisor.verified = True
    report = supervisor.root / 'acceptance.json'
    write_private(report, {'version': 1, 'modes': {'hybrid': True}})
    supervisor.capabilities()
    caps = service.capabilities(supervisor.settings)
    assert not caps['available'] and not caps['modes']['hybrid']['validated']
    write_private(report, {'version': 1, 'runtime_fingerprint': supervisor.runtime_fingerprint,
        'protocol': PROTOCOL, 'image_id': 'sha256:' + 'f' * 64, 'native_revision': None,
        'modes': {'hybrid': True}})
    supervisor.capabilities()
    assert not service.capabilities(supervisor.settings)['modes']['hybrid']['enabled']


def test_only_matching_installed_runtime_and_protocol_acceptance_is_enabled(managed):
    supervisor, _, _, _ = managed
    supervisor.validation = False
    supervisor.verified = True
    write_private(supervisor.root / 'acceptance.json', {'version': 1,
        'runtime_fingerprint': supervisor.runtime_fingerprint, 'protocol': PROTOCOL,
        'image_id': supervisor.image_id, 'native_revision': None, 'modes': {'hybrid': True}})
    supervisor.capabilities()
    caps = service.capabilities(supervisor.settings)
    assert caps['available'] and caps['modes']['hybrid']['validated'] and caps['modes']['hybrid']['enabled']
    assert not caps['modes']['multi-container']['enabled']
