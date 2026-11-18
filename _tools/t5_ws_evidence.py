"""t5 S3 evidence: raw WS RPC response bodies for the market namespace.

Captures method + params + full response frame, verbatim JSON, for
market.search / market.info / market.uninstall against the live gateway
(guest handshake, same as the app uses). Complements run Q's
F2.market.install / tools.catalog frames so t6 review sees the whole
market.* RPC surface as raw bodies.
"""

import asyncio
import json
import pathlib
import secrets

import websockets

BASE = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/rpc")
OUT.mkdir(parents=True, exist_ok=True)


async def call(ws, rid, method, params, ack=None):
    await ws.send(json.dumps({"type": "req", "id": rid, "method": method, "params": params}))
    if ack is not None:
        return None  # caller reads the ack frame itself (e.g. connect → hello-ok)
    while True:
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=20))
        if frame.get("type") == "res" and frame.get("id") == rid:
            return frame


async def wait_type(ws, ttype, rid=None):
    while True:
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=20))
        if frame.get("type") == ttype:
            return frame
        if frame.get("type") == "res" and rid and frame.get("id") == rid:
            return frame


async def main():
    key = "osqg_" + secrets.token_urlsafe(32)[:43]
    async with websockets.connect(BASE, max_size=None) as ws:
        # server greets with connect.challenge; answer with the guest connect
        # frame the webui sends (protocol 3).
        while True:
            frame = json.loads(await ws.recv())
            if frame.get("type") == "event" and frame.get("event") == "connect.challenge":
                break
        # Client must send connect first; server then answers hello-ok (protocol 3),
        # not a plain res — same expectation as the Playwright wsProbe.
        await call(ws, "p0", "connect", {"minProtocol": 3, "maxProtocol": 3, "auth": {"guestSessionKey": key}}, ack=True)
        hello = await wait_type(ws, "hello-ok", "p0")
        (OUT / "00-connect.handshake.json").write_text(
            json.dumps({"challenge": "consumed", "connect": hello}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        calls = [
            ("01-market.search.demo", "market.search", {"query": "demo"}),
            ("02-market.info.demo.weather", "market.info", {"listingId": "demo.weather"}),
            ("03-market.outdated.v1-baseline", "market.outdated", {}),
            ("03b-market.sources", "market.sources", {}),
            ("04-market.uninstall.demo.weather", "market.uninstall", {"listingId": "demo.weather"}),
            ("05-market.uninstall.sqplug-demo-wx", "market.uninstall", {"listingId": "sqplug-demo-wx"}),
            ("06-market.uninstall.retry-gone", "market.uninstall", {"listingId": "demo.weather"}),
        ]
        for name, method, params in calls:
            res = await call(ws, "p" + name[1:3], method, params)
            (OUT / f"{name}.json").write_text(
                json.dumps({"method": method, "params": params, "frame": res}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            payload = res.get("payload") or {}
            data = payload.get("data") if isinstance(payload, dict) else None
            msg = (data or {}).get("message") if isinstance(data, dict) else None
            ok = payload.get("ok") if isinstance(payload, dict) else res.get("ok")
            print(f"{name}: res.ok={res.get('ok')} payload.ok={ok} msg={str(msg)[:70]!r}")


asyncio.run(main())
