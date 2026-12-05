"""Run the existing desktop broker inside one managed attempt's bounded scope."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time

from jobagent.execution.context import ManagedContextError, current


@contextmanager
def broker(scope):
    """Keep desktop Chrome, its proxy and browser permit owned until physical stop.

    Args:
        scope: Exact live managed attempt using its own private X display/profile.

    Yields:
        The attempt-local Unix broker socket. No shared host broker is contacted.
    """
    from jobagent.tools import desktop_browser as desktop
    if current() != scope or not os.environ.get('JOBAGENT_BROWSER_URL'):
        raise ManagedContextError('Managed desktop fallback requires its private live display')
    scope.assert_live()
    root = scope.private_state / desktop.ROOT
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    socket = root / 'bridge.sock'
    with scope.resource('browser', retain_until_stopped=True):
        if socket.exists():
            raise ManagedContextError('An existing managed desktop broker requires reconciliation')
        env = {**os.environ, 'JOBAGENT_DESKTOP_VIEW_URL': os.environ['JOBAGENT_BROWSER_URL']}
        log = (root / 'broker.log').open('ab')
        try:
            process = subprocess.Popen([sys.executable, '-I', '-m', 'jobagent.execution.desktop', '--root', str(root)],
                                       stdout=log, stderr=subprocess.STDOUT, env=env)
        finally:
            log.close()
        deadline = time.monotonic() + 15
        while not socket.exists():
            scope.assert_live()
            if process.poll() is not None or time.monotonic() >= deadline:
                raise ManagedContextError('Attempt-owned desktop broker did not become ready')
            time.sleep(.05)
        yield socket
        # CDP disconnection leaves Chrome/proxy alive for the rest of this phase.
        # The attempt subreaper must stop all of them before releasing the permit.


def main():
    """Serve a constant trusted module under the inherited attempt cgroup/display."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    root = parser.parse_args().root.resolve()
    scope = current()
    from jobagent.tools import desktop_browser as desktop
    if scope is None or root != (scope.private_state / desktop.ROOT).resolve():
        raise ManagedContextError('Desktop broker is outside its attempt profile')
    scope.assert_live()
    desktop.serve(root)


if __name__ == '__main__':
    main()
