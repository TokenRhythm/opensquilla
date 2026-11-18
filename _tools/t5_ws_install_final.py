"""t5 final: real-bundled-corpus install through gateway WS RPC.

The index now contains the 75 official bundled listings (built via
`opensquilla market index build`). Installs two real skills via
market.install (the SPEC-006 §2 write path — requires the F2-fixed gateway
on port 18813), then uninstalls them to leave the throwaway home clean.
Frames archived under D:/tmp/osq-t5evidence/rpc as I*.json.
"""

import asyncio
import json
import pathlib
import secrets

import websockets

BASE = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/rpc")
OUT.mkdir(parents=True, exist_ok=True)


async def recv_until(ws, pred, timeout=90):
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


def data_of(res):
    e = env_of(res)
    d = e.get("data") if isinstance(e, dict) else None
    if isinstance(d, dict) and isinstance(d.get("data"), dict):
        return d["data"]
    return d if isinstance(d, dict) else {}


async def main():
    key = "osqg_" + secrets.token_urlsafe(32)[:43]
    async with websockets.connect(BASE, max_size=None) as ws:
        await recv_until(ws, lambda f: f.get("type") == "event" and f.get("event") == "connect.challenge")
        await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect",
                                  "params": {"minProtocol": 3, "maxProtocol": 3,
                                             "auth": {"guestSessionKey": key}}}))
        await recv_until(ws, lambda f: f.get("type") == "hello-ok")

        for rid, method, params, name in [
            ("i1", "market.install", {"listingId": "skill.daily-news-briefing", "confirmRisk": False}, "I1-install-real-noflag"),
            ("i2", "market.install", {"listingId": "skill.daily-news-briefing", "confirmRisk": True}, "I2-install-real-confirm"),
            ("i3", "market.uninstall", {"listingId": "skill.daily-news-briefing"}, "I3-uninstall-real"),
        ]:
            r = await call(ws, rid, method, params)
            (OUT / f"{name}.json").write_text(json.dumps(
                {"method": method, "params": params, "frame": r}, ensure_ascii=False, indent=2), encoding="utf-8")
            d = data_of(r)
            print(f"{name}: ok={env_of(r).get('ok')} needsConfirmation={d.get('needsConfirmation')} msg={str(d.get('message'))[:110]!r}")


asyncio.run(main())
