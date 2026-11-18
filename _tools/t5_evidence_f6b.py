"""t5: F6 — three home resolvers, three different directories.

Proves the root cause behind the gateway write-path failures without
touching the running gateway: the market stack resolves "<home>" through
three inconsistent helpers. Run from the repo root.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
OUT = pathlib.Path("D:/tmp/osq-t5evidence")
HOME = pathlib.Path("D:/tmp/osq-t5home")

# Scenario: operator puts the index in a state dir (as CLI does), gateway was
# started without the env var. Each resolver gets a different answer.
os.environ["OPENSQUILLA_STATE_DIR"] = str(HOME)
os.environ.pop("OPEN_SQUILLA_HOME", None)

from opensquilla.paths import default_opensquilla_home  # noqa: E402
from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market.sources.base import source_root_from_config  # noqa: E402
import opensquilla.market.transaction as tx  # noqa: E402

report = {}
report["default_opensquilla_home (OPENSQUILLA_STATE_DIR)"] = str(default_opensquilla_home())
idx = getattr(tx, "market_index_path", None)
report["transaction.market_index_path() (write service default)"] = str(idx()) if idx else "n/a"
report["read_surface._home_or_none() (registry; prefers OPEN_SQUILLA_HOME)"] = str(read_surface._home_or_none())
report["source_root_from_config('bundled') (t13 adapters; OPEN_SQUILLA_HOME)"] = str(source_root_from_config("bundled"))

# And the smoking gun for the "not wired" sources message: the *gateway*
# process env (no OPENSQUILLA_STATE_DIR) resolves home to ~/.opensquilla,
# which has no market/sources.json — while the fixture home does.
fake = pathlib.Path("D:/tmp/osq-t5f6")
shutil.rmtree(fake, ignore_errors=True)
(fake / "market").mkdir(parents=True)
del os.environ["OPENSQUILLA_STATE_DIR"]
os.environ["HOME"] = str(fake)
os.environ.pop("OPEN_SQUILLA_HOME", None)
import importlib  # noqa: E402

importlib.reload(sys.modules["opensquilla.paths"])
importlib.reload(sys.modules["opensquilla.market.read_surface"])
from opensquilla.paths import default_opensquilla_home as h2  # noqa: E402

home = h2()
srcs = home / "market" / "sources.json"
report["gateway-env home (no STATE_DIR)"] = str(home)
report["-> sources.json present?"] = srcs.is_file()
report["-> registry reads {} => market.index.build says 'not wired'"] = (
    read_surface._read_sources_file(srcs) == {}
)
print(json.dumps(report, indent=2, ensure_ascii=False))
(OUT / "F6.home-split-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

# Reproduce the market.sources "Source registry is not wired" against the
# live gateway: it runs in the real user home, whose sources.json does not
# exist (the fixture registry lives in D:/tmp/osq-t5home instead).
