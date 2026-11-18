"""t5: does the REAL index make market.install work through gateway RPC?

Writes a genuine built index (75 bundled listings) to the live gateway's home,
then calls market.install for a low-risk real listing and a high-risk one over
WS. Distinguishes: F2 = write service lacks catalog_path entirely (always
'No market index is present') vs F6 = home resolution split (read surface
finds it, write path does not / finds another home).
"""

import asyncio
import json
import pathlib
import re
import secrets
import shutil
import subprocess
import sys

import websockets

BASE = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/rpc")
HOME = pathlib.Path("D:/tmp/osq-t5home")


async def recv_until(ws, pred, timeout=60):
    while True:
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
        if pred(frame):
            return frame


async def call(ws, rid, method, params):
    await ws.send(json.dumps({"type": "req", "id": rid, "method": method, "params": params}))
    return await recv_until(ws, lambda f: f.get("type") == "res" and f.get("id") == rid)


def env_of(res):
    p = res.get("payload")
    return p if isinstance(p, dict) else res


def msg_of(res):
    e = env_of(res)
    d = e.get("data") if isinstance(e, dict) else None
    dd = d.get("data") if isinstance(d, dict) else None
    return (dd or d or {}).get("message") if isinstance((dd or d), dict) else None


async def main():
    # 1. Build a REAL index into the live home using the CLI.
    home_env = {**__import__('os').environ,
                "OPENSQUILLA_STATE_DIR": str(HOME),
                "PYTHONPATH": str(pathlib.Path("D:/Harness专用/DSH/opensquilla构建") / "src")}
    home_env.pop("OPENSQUILLA_MARKET_E2E", None)
    r = subprocess.run(
        [r"C:/Program Files/Python312/Scripts/opensquilla.exe", "market", "index", "build", "--include-bundled"],
        env=home_env, capture_output=True, text=True, timeout=180, encoding="utf-8", errors="replace",
    )
    print("CLI index build rc=", r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[:160])
    idx = HOME / "market" / "index" / "catalog.json"
    text = idx.read_text(encoding="utf-8")
    ids = sorted(set(re.findall(r'"id":\s*"([^"]+)"', text)))
    print("real index listings:", len(ids), "sample:", ids[:4])
    assert ids, "index build did not produce a catalog"

    # 2. RPC: search (read surface), install without confirm (risk gate),
    # install with confirm on a low-risk listing.
    key = "osqg_" + secrets.token_urlsafe(32)[:43]
    async with websockets.connect(BASE, max_size=None) as ws:
        await recv_until(ws, lambda f: f.get("type") == "event" and f.get("event") == "connect.challenge")
        await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect",
                                  "params": {"minProtocol": 3, "maxProtocol": 3,
                                             "auth": {"guestSessionKey": key}}}))
        await recv_until(ws, lambda f: f.get("type") == "hello-ok")

        s = await call(ws, "p1", "market.search", {"query": "dubbing"})
        (OUT / "H1-search.real-index.json").write_text(json.dumps(
            {"method": "market.search", "params": {"query": "dubbing"}, "frame": s}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("search(dubbing):", str(msg_of(s))[:80])

        target = next((i for i in ids if "dubbing" in i), ids[0])
        i1 = await call(ws, "p2", "market.install", {"listingId": target, "confirmRisk": False})
        (OUT / f"H2-install-noflag.{target}.json").write_text(json.dumps(
            {"method": "market.install", "params": {"listingId": target, "confirmRisk": False}, "frame": i1},
            ensure_ascii=False, indent=2), encoding="utf-8")
        e = env_of(i1)
        d = e.get("data") if isinstance(e, dict) else {}
        needs = (d.get("data") or {}).get("needsConfirmation") if isinstance(d, dict) else None
        print(f"install {target} confirmRisk=false -> ok={e.get('ok') if isinstance(e,dict) else '?'} needsConfirmation={needs} msg={str(msg_of(i1))[:90]!r}")

        i2 = await call(ws, "p3", "market.install", {"listingId": target, "confirmRisk": True})
        (OUT / f"H3-install-confirm.{target}.json").write_text(json.dumps(
            {"method": "market.install", "params": {"listingId": target, "confirmRisk": True}, "frame": i2},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"install {target} confirmRisk=true -> msg={str(msg_of(i2))[:120]!r}")


asyncio.run(main())
