"""Load `ark-core`'s test fixtures by path, never by the bare name `conftest`.

Both `packages/ark-core/tests` and `packages/ark-agent/tests` have a `conftest.py` and neither
directory is a package, so `from conftest import ...` resolves to whichever directory entered
`sys.path` first. Run a single file and it is the right one; run several packages together and
`ark-agent`'s copy can win, turning a correct test into an `ImportError`. A test that needs a
fixture *function* (rather than the pytest fixture itself) gets it from here instead.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_CORE_CONFTEST = Path(__file__).resolve().parent / "conftest.py"
_MODULE_NAME = "_ark_core_tests_conftest"


def core_conftest() -> ModuleType:
    """`ark-core`'s `tests/conftest.py` as a module, loaded once and cached by absolute path."""
    found = sys.modules.get(_MODULE_NAME)
    if found is not None:
        return found
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, _CORE_CONFTEST)
    if spec is None or spec.loader is None:  # pragma: no cover - a moved or deleted conftest
        raise ImportError(f"cannot load {_CORE_CONFTEST}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


#: The fixture helpers a test may need to call directly, re-exported under this module's name so
#: no test has to write the ambiguous `from conftest import ...`.
ArkServer = core_conftest().ArkServer
make_vault = core_conftest().make_vault
_free_port = core_conftest()._free_port
_read_token = core_conftest()._read_token
_wait_until_listening = core_conftest()._wait_until_listening