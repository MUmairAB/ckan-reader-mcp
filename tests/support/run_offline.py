"""Run a module as a script with the offline guard already in place.

Usage: python -m tests.support.run_offline MODULE [ARGUMENT ...]

Tests start every child process this way, so a server running in a subprocess
is held to the same rule as the test process: nothing leaves this machine.
"""

import runpy
import sys

from tests.support import offline


def main() -> None:
    """Install the guard, then hand over to the module named on the command line."""
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    offline.install()
    sys.argv = sys.argv[1:]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
