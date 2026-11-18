"""t5: install the FULL bundled official corpus (75 skills) through the real
gateway RPC path — market.index.build(includeBundled) then install 3 samples
via market.install over WS. Proves the SPEC-006 §2 RPC install contract with a
real corpus instead of the fixture, and produces GUI-visible install state.

Runs the gateway-resolved home (OPENSQUILLA_STATE_DIR must match the live
gateway). Read-before-write note: index.build writes <home>/market/index/
catalog.json (fixture snapshot gets replaced — this is a throwaway home).
"""

import asyncio
import json
import pathlib
import secrets

import websockets

BASE = "ws://127.0.0.1:18812/ws"
OUT = pathlib.Path("D:/tmp/osq-t5evidence/rpc")
OUT.mkdir(parents=True, exist_ok=True)


async def recv_until(ws, pred, timeout=120):
    while True:
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
        if pred(frame):
            return frame


async def call(ws, rid, method, params):
    await ws.send(json.dumps({"type": "req", "id": rid, "method": method, "params": params}))
    return await recv_until(ws, lambda f: f.get("type") == "res" and f.get("id") == rid)


def envelope(res):
    payload = res.get("payload")
    if isinstance(payload, dict):
        return payload
    return res


async def main():
    key = "osqg_" + secrets.token_urlsafe(32)[:43]
    async with websockets.connect(BASE, max_size=None) as ws:
        await recv_until(ws, lambda f: f.get("type") == "event" and f.get("event") == "connect.challenge")
        await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect",
                                  "params": {"minProtocol": 3, "maxProtocol": 3,
                                             "auth": {"guestSessionKey": key}}}))
        await recv_until(ws, lambda f: f.get("type") == "hello-ok")

        b = await call(ws, "p1", "market.index.build", {"includeBundled": True})
        env = envelope(b)
        (OUT / "G1-index.build.bundled.json").write_text(
            json.dumps({"method": "market.index.build", "params": {"includeBundled": True}, "frame": b},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        print("index.build:", json.dumps(env, ensure_ascii=False)[:200])

        s = await call(ws, "p2", "market.search", {"query": ""})
        ss = json.dumps(s, ensure_ascii=False)
        (OUT / "G2-index.build.market.search.json").write_text(
            json.dumps({"method": "market.search", "params": {"query": ""}, "frame": s},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            listings = env["data"]["data"]["listings"]
        except Exception:
            listings = None
        import re
        ids = sorted(set(re.findall(r'"id": "([^"]+)"', ss)))
        print(f"search total ids in frame: {len(ids)}")

        # pick 3 installable real listings (skills live under id namespace?)
        samples = [i for i in ids if not i.startswith("demo.")][:3]
        print("samples:", samples)
        for n, lid in enumerate(samples):
            r = await call(ws, f"g{n}", "market.install", {"listingId": lid, "confirmRisk": True})
            env = envelope(r)
            (OUT / f"G3-install.{lid}.json").write_text(
                json.dumps({"method": "market.install", "params": {"listingId": lid, "confirmRisk": True},
                            "frame": r}, ensure_ascii=False, indent=2), encoding="utf-8")
            d = (env or {}).get("data") if isinstance(env, dict) else None
            dd = (d or {}).get("data") if isinstance(d, dict) else None
            msg = (dd or d or {}).get("message") if isinstance((dd or d), dict) else None
            print(f"install {lid}: ok={env.get('ok') if isinstance(env, dict) else '?'} msg={str(msg)[:90]!r}")


asyncio.run(main())
