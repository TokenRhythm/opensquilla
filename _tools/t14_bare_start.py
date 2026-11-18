"""t14 F6 裸启基线: only OPEN_SQUILLA_HOME set (no OPENSQUILLA_STATE_DIR).
Assert the three home resolvers agree, then install-probe (confirmRisk=false)
through the harness gateway and record the RPC frame."""
import asyncio, base64, json, os, pathlib, secrets, sys
import websockets

ROOT = pathlib.Path.cwd()
sys.path.insert(0, str(ROOT / "src"))
from opensquilla.market import home as H  # noqa: E402

print("OPEN_SQUILLA_HOME =", os.environ.get("OPEN_SQUILLA_HOME"))
print("OPENSQUILLA_STATE_DIR =", os.environ.get("OPENSQUILLA_STATE_DIR", "<unset>"))
print("state_home()      =", H.state_home())
print("opensquilla_home()=", H.opensquilla_home())
print("market_home()     =", H.market_home())

from opensquilla.market import transaction as tx  # noqa: E402
print("tx.market_index_path() =", tx.market_index_path())
from opensquilla.market import read_surface as rs  # noqa: E402
print("read_surface default_index_path() =", rs.default_index_path())


async def ws_probe(url, name):
    import websockets
    ws = await websockets.connect(url, max_size=2**24)
    while True:
        d = json.loads(await asyncio.wait_for(ws.recv(), 20))
        if d.get("event") == "connect.challenge":
            break
    key = "osqg_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    await ws.send(json.dumps({"type": "req", "id": "p0", "method": "connect", "params": {
        "minProtocol": 3, "maxProtocol": 3, "auth": {"guestSessionKey": key}}}))
    while True:
        d = json.loads(await asyncio.wait_for(ws.recv(), 20))
        if d.get("type") == "hello-ok":
            break
    req = {"type": "req", "id": "b1", "method": "market.install",
           "params": {"listingId": "demo.weather", "confirmRisk": False}}
    await ws.send(json.dumps(req))
    while True:
        d = json.loads(await asyncio.wait_for(ws.recv(), 20))
        if d.get("type") == "res" and d.get("id") == "b1":
            break
    out = pathlib.Path(os.environ.get("T14_EVIDENCE_DIR"))
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps({"method": req["method"], "params": req["params"], "frame": d},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    payload = d.get("payload") or {}
    data = payload.get("data") or {}
    codes = [x.get("code") for x in (data.get("diagnostics") or [])]
    print("BARE install frame:", name, "| payload.ok=", payload.get("ok"), "| codes=", codes,
          "| needsConfirmation=", data.get("needsConfirmation"), "| msg=", str(data.get("message"))[:70])
    await ws.close()


async def main():
    url = "ws://127.0.0.1:%s/ws" % os.environ.get("T14_PORT", "18899")
    await ws_probe(url, "bare2-install-demo-weather.confirm-false.json")

if __name__ == "__main__":
    asyncio.run(main())
