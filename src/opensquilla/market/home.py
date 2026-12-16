"""Market home resolution — the single door for ``<home>/market`` paths (F6).

Dual-domain law (SPEC-004 §2; captain t13 ruling)
-------------------------------------------------
Two homes coexist by design and MUST NOT be conflated:

* **State domain** — :func:`opensquilla.paths.default_opensquilla_home`
  (``OPENSQUILLA_STATE_DIR`` → profile → ``~/.opensquilla``).  The hub
  lockfile (``skills-lock.json``) and the gateway ``config.toml`` live here.
  The loader's lockfile default and every hub-facing path keep resolving in
  this domain so market annotations always land on the very lock the gateway
  reads (:mod:`opensquilla.market.loader` documents the split).

* **Market domain** — this module.  ``OPEN_SQUILLA_HOME`` wins when set
  (historic read-surface priority, unchanged), otherwise the state home is
  used.  Everything under ``<home>/market`` — the install mirror, the built
  index, the audit channel, the source registry — resolves here, so the
  install transaction, the read surfaces and the boot loader agree even when
  only one of the two environment variables is exported (the F6 split).

``gateway_config_path()`` and the lockfile deliberately stay on the state
domain; do not route them through this module.
"""

from __future__ import annotations

import os
from pathlib import Path

from opensquilla.paths import default_opensquilla_home

__all__ = ["state_home", "opensquilla_home", "market_home"]


def state_home() -> Path:
    """The STATE-domain home (hub lockfile / gateway config neighbourhood)."""

    return default_opensquilla_home()


def opensquilla_home() -> Path:
    """The MARKET-domain home: ``OPEN_SQUILLA_HOME`` else :func:`state_home`.

    Empty / whitespace-only overrides are treated as unset (mirrors the
    ``OPENSQUILLA_STATE_DIR`` rule inside
    :func:`opensquilla.paths.default_opensquilla_home`).
    """

    override = os.environ.get("OPEN_SQUILLA_HOME", "")
    stripped = override.strip()
    if stripped:
        return Path(stripped)
    return state_home()


def market_home() -> Path:
    """``<market home>/market`` — root of mirror / index / audit / registry."""

    return opensquilla_home() / "market"
