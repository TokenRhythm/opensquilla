import json, os, pathlib, urllib.request

h = pathlib.Path(os.environ["OPENSQUILLA_STATE_DIR"])
lock = json.loads((h / "skills-lock.json").read_text(encoding="utf-8"))
rows = []
for k, e in sorted(lock.get("installed", {}).items()):
    rows.append(
        {
            "key": k,
            "kind": e.get("kind"),
            "listing_id": e.get("listing_id"),
            "pinned_sha256": e.get("pinned_sha256"),
            "version": e.get("version"),
        }
    )
out = {"lockEntries": rows}
audit = h / "market" / "audit.log"
out["bootLoadLines"] = [
    line.strip()
    for line in audit.read_text(encoding="utf-8").splitlines()
    if "gateway.boot" in line
] if audit.exists() else []
pathlib.Path(os.environ["OUT"]).write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8"
)
print(json.dumps(out, ensure_ascii=False)[:400])
