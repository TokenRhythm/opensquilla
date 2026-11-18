"""t14 harness gateway: production gateway + OFFLINE market router (throwaway).

Boots the real run_gateway; monkeypatches ONLY
transaction.build_market_install_service so the returned service carries the
e2e stub router (offline cite fetch) instead of the network default.
Catalog/home resolution, RPC handlers, envelopes, unmount symmetry and auth
stay production code.

Env: OPENSQUILLA_STATE_DIR (home) + OPENSQUILLA_MARKET_E2E (hook dir).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
HOOK = Path(os.environ["OPENSQUILLA_MARKET_E2E"])
sys.path.insert(0, str(HOOK))

from opensquilla.market import transaction as tx  # noqa: E402
import e2e_source  # noqa: E402
from opensquilla.skills.hub.router import SourceRouter  # noqa: E402

_real_build = tx.build_market_install_service



def _offline_build(*args, **kwargs):
    kwargs["router"] = SourceRouter([e2e_source.E2eStubSource()])
    return _real_build(*args, **kwargs)


tx.build_market_install_service = _offline_build
import opensquilla.gateway.rpc_market as rpc_market  # noqa: E402

rpc_market.build_market_install_service = _offline_build

def _offline_router():
    return SourceRouter([e2e_source.E2eStubSource()])


import opensquilla.skills.hub.defaults as _defaults

_defaults.get_default_skill_router = _offline_router
import opensquilla.gateway.boot as _boot

if hasattr(_boot, "get_default_skill_router"):
    _boot.get_default_skill_router = _offline_router
if hasattr(_boot, "build_default_skill_management_service"):
    _real_mgmt = _boot.build_default_skill_management_service

    def _offline_mgmt(*a, **k):
        k["router"] = _offline_router()
        return _real_mgmt(*a, **k)

    _boot.build_default_skill_management_service = _offline_mgmt


# --- hold the profile writer lease so build_services' recovery gate passes ---
from opensquilla.recovery.locking import ProfileOperationLock  # noqa: E402
from opensquilla.market.home import state_home as _state_home  # noqa: E402

_LOCK = ProfileOperationLock(_state_home())
_LOCK.acquire()

if __name__ == "__main__":
    from opensquilla.cli.gateway_cmd import run_gateway

    run_gateway(port=int(os.environ.get('T14_PORT','18899')), bind="127.0.0.1", listen="", debug=False, config_path=None)
