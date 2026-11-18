"""t14 WS frames: record {method,params,frame} for market.* against harness gw."""
import asyncio, base64, json, os, pathlib, secrets, sys
import websockets

URL = os.environ.get("T14_WS_URL", "ws://127.0.0.1:18899/ws")
OUT = pathlib.Path(os.environ.get("OPENSQUILLA_STATE_DIR")) / "shots" / "rpc"
OUT.mkdir(parents=True, exist_ok=True)


def guest_key():
    return "osqg_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


async def recv_until(ws, pred, what, timeout=20):
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout)
        d = json.loads(raw)
        if pred(d):
            return d
        # ignore interleaved events


async def main():
    ws = await websockets.connect(URL, max_size=2**24)
    await recv_until(ws, lambda d: d.get("event") == "connect.challenge", "challenge")
    await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect", "params": {
        "minProtocol": 3, "maxProtocol": 3,
        "auth": {"guestSessionKey": guest_key()}}}))
    await recv_until(ws, lambda d: d.get("type") == "hello-ok", "hello-ok")
    rid = 0

    async def call(method, params, name):
        nonlocal rid
        rid += 1
        i = f"r{rid}"
        req = {"type": "req", "id": i, "method": method, "params": params}
        await ws.send(json.dumps(req))
        frame = await recv_until(ws, lambda d, i=i: d.get("type") == "res" and d.get("id") == i, i)
        (OUT / f"{name}.json").write_text(json.dumps(
            {"method": method, "params": params, "frame": frame}, ensure_ascii=False, indent=1),
            encoding="utf-8")
        payload = frame.get("payload", {})
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        msg = str(data.get("message", payload.get("message", "")))[:90] if isinstance(data, dict) else ""
        print(f"{name}: res.ok={frame.get('ok')} payload.ok={payload.get('ok') if isinstance(payload, dict) else '?'} :: {msg}")
        return frame

    await call("market.search", {"query": "demo"}, "ws-01-search.demo")
    await call("market.info", {"listingId": "demo.weather"}, "ws-02-info.demo-weather")
    await call("market.outdated", {}, "ws-03-outdated.v1-clean")
    # F2 recheck leg1: risk listing, confirmRisk=false -> needsConfirmation TRUE (catalog gate passed)
    await call("market.install", {"listingId": "demo.greet", "confirmRisk": False}, "ws-04-install-greet-leg1-needsConfirmation")
    # leg2: confirmRisk=true -> offline e2e router completes install (harness seam)
    await call("market.install", {"listingId": "demo.greet", "confirmRisk": True}, "ws-05-install-greet-leg2-confirm")
    await ws.close()

asyncio.run(main())
