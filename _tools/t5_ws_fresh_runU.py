"""Fresh WS capture of market.search / market.info / market.outdated(v1) /
market.uninstall against the live gateway 18812 (home2, env=OPENSQUILLA_STATE_DIR).

Preconditions (buildops run U'): home2 seeded v1, weather+wx installed,
gateway booted with boot-load audit line. Output -> D:/tmp/osq-t5evidence/runU/
"""

import asyncio
import base64
import json
import os
import pathlib

import websockets

URL = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/runU/rpc-fresh")
OUT.mkdir(parents=True, exist_ok=True)


def guest_key() -> str:
    return "osqg_" + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


async def recv_until(ws, pred, timeout=15):
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        if pred(msg):
            return msg


async def main():
    rid = 0
    async with websockets.connect(URL, max_size=64 * 1024 * 1024) as ws:
        await recv_until(ws, lambda d: d.get("type") == "event" and d.get("event") == "connect.challenge")
        rid += 1
        cid = f"p{rid}"
        await ws.send(json.dumps({
            "type": "req", "id": cid, "method": "connect",
            "params": {"minProtocol": 3, "maxProtocol": 3, "auth": {"guestSessionKey": guest_key()}},
        }))
        hello = await recv_until(ws, lambda d: d.get("type") == "hello-ok" or (d.get("type") == "res" and d.get("id") == cid))
        (OUT / "00-connect.handshake.json").write_text(json.dumps({"frame": hello}, ensure_ascii=False, indent=2), encoding="utf-8")

        async def call(method, params, tag):
            nonlocal rid
            rid += 1
            mid = f"p{rid}"
            await ws.send(json.dumps({"type": "req", "id": mid, "method": method, "params": params}))
            frame = await recv_until(ws, lambda d, m=mid: d.get("type") == "res" and d.get("id") == m, timeout=20)
            (OUT / f"{tag}.json").write_text(json.dumps({"method": method, "params": params, "frame": frame}, ensure_ascii=False, indent=2), encoding="utf-8")
            payload = frame.get("payload") or {}
            data = payload.get("data") or {}
            print(f"{tag}: res.ok={frame.get('ok')} payload.ok={payload.get('ok')} msg={data.get('message') or payload.get('error') or ''!s:.60}")
            return frame

        await call("market.search", {"query": "demo"}, "fresh-market.search")
        await call("market.info", {"listingId": "demo.weather"}, "fresh-market.info")
        await call("market.outdated", {}, "fresh-market.outdated.v1")
        await call("market.uninstall", {"listingId": "demo.weather"}, "fresh-market.uninstall.skill")
        await call("market.uninstall", {"listingId": "sqplug-demo-wx"}, "fresh-market.uninstall.plugin")


asyncio.run(main())
