"""t5 evidence F6: home env-var split makes market.sources read a different
home than market.search / the write path.

Precondition: gateway running with OPENSQUILLA_STATE_DIR=<throwaway home> and
OPEN_SQUILLA_HOME unset. The throwaway home has market/sources.json.
Expected (if F6 real): market.sources -> 'Source registry is not wired'
while market.search returns listings.
"""

import asyncio
import json
import pathlib
import secrets
import sys

import websockets

BASE = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/rpc")


async def recv_until(ws, pred, timeout=20):
    while True:
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
        if pred(frame):
            return frame


async def call(ws, rid, method, params):
    await ws.send(json.dumps({"type": "req", "id": rid, "method": method, "params": params}))
    return await recv_until(ws, lambda f: f.get("type") == "res" and f.get("id") == rid)


async def probe(tag):
    key = "osqg_" + secrets.token_urlsafe(32)[:43]
    async with websockets.connect(BASE, max_size=None) as ws:
        await recv_until(ws, lambda f: f.get("type") == "event" and f.get("event") == "connect.challenge")
        await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect",
                                  "params": {"minProtocol": 3, "maxProtocol": 3,
                                             "auth": {"guestSessionKey": key}}}))
        await recv_until(ws, lambda f: f.get("type") == "hello-ok")
        s = await call(ws, "p1", "market.sources", {})
        r = await call(ws, "p2", "market.search", {"query": "demo"})
        smsg = (((s.get("payload") or {}).get("data") or {}).get("message"))
        n = len((((r.get("payload") or {}).get("data") or {}).get("data") or {}).get("listings", [])) \
            if isinstance(r.get("payload"), dict) else -1
        rs = json.dumps(r)
        found = '"demo.weather"' in rs
        print(f"[{tag}] market.sources.message={smsg!r} | market.search ok listings>0={found}")
        (OUT / f"F6.{tag}.sources.json").write_text(
            json.dumps({"method": "market.sources", "frame": s}, ensure_ascii=False, indent=2), encoding="utf-8")
        (OUT / f"F6.{tag}.search.json").write_text(
            json.dumps({"method": "market.search", "params": {"query": "demo"}, "frame": r},
                       ensure_ascii=False, indent=2), encoding="utf-8")


async def main():
    home = sys.argv[1]
    pathlib.Path(home).mkdir(parents=True, exist_ok=True)
    src = pathlib.Path("D:/tmp/osq-t5home/market/sources.json")
    if src.exists():
        pathlib.Path(home, "market").mkdir(exist_ok=True)
        pathlib.Path(home, "market", "sources.json").write_bytes(src.read_bytes())
    # A: STATE_DIR points at this home, OPEN_SQUILLA_HOME unset.
    import os
    os.environ["OPENSQUILLA_STATE_DIR"] = str(pathlib.Path(home).resolve())
    os.environ.pop("OPEN_SQUILLA_HOME", None)
    await probe("A.state-dir")
    # B: additionally OPEN_SQUILLA_HOME=<throwaway t5home>. The gateway process
    # does not see this (we cannot set another process's env), so B is only
    # meaningful for the CLI read surface — skip live probe, document instead.


asyncio.run(main())
