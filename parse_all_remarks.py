import json
from config import DATA_DIR, PRIMARY_MODEL
from constraint_parser import ConstraintParser
with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
    songs = json.load(f)
with open(DATA_DIR / "raw_remarks.json", encoding="utf-8") as f:
    remarks = json.load(f)
song_map = {s["song_id"]: s["song_name"] for s in songs}
parser = ConstraintParser(songs, model=PRIMARY_MODEL)
all_constraints = []
logs = []
c_idx = 1
for i, r in enumerate(remarks, 1):
    out = parser.parse_remark(r["song_id"], r["song_name"], r["raw_remark"])
    logs.append({"index": i, **r, **out})
    if out["ok"]:
        cs = out["result"]["constraints"]
        for c in cs:
            c["constraint_id"] = f"C{c_idx:03d}"
            c_idx += 1
            all_constraints.append(c)
        tag = "FAST" if out["fast_path"] else f"att={out['attempts']} {out['elapsed_seconds']}s"
        print(f"[{i:02d}/{len(remarks)}] OK   ({tag}) | {r['song_id']} {r['song_name']} | '{r['raw_remark']}'")
        for c in cs:
            extra = ""
            if c["type"] == "relative_order":
                refs = [f"{sid}({song_map.get(sid, '?')})" for sid in c["params"]["reference_song_ids"]]
                extra = f" -> refs={refs}"
            print(f"      -> [{c['constraint_id']}] ({c['priority']}) {c['type']} {c['params']}{extra}")
    else:
        print(f"[{i:02d}/{len(remarks)}] FAIL | {r['song_id']} {r['song_name']} | '{r['raw_remark']}' | {out['errors']}")
output_payload = {
    "model": PRIMARY_MODEL,
    "total_songs": len(songs),
    "total_remarks": len(remarks),
    "parsed_ok_count": sum(1 for x in logs if x["ok"]),
    "total_constraints": len(all_constraints),
    "constraints": all_constraints,
    "detailed_logs": logs,
}
out_path = DATA_DIR / "parsed_constraints.json"
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(output_payload, f, ensure_ascii=False, indent=2)
print("=" * 70)
print(f"Done! {output_payload['parsed_ok_count']}/{len(remarks)} remarks parsed OK, "
      f"total {len(all_constraints)} constraints saved to {out_path}")
