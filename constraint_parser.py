import json
from pathlib import Path
from config import DATA_DIR, PRIMARY_MODEL
from llm_client import call_llm, extract_json
from schemas import ParseResult
from prompts.parser_prompt import build_parser_system_prompt, build_parser_user_prompt
NO_CONSTRAINT_WORDS = {"", "皆可", "都行", "都可以", "都可", "無", "沒有"}
class ConstraintParser:
    def __init__(self, songs: list[dict], model: str = PRIMARY_MODEL):
        self.songs = songs
        self.song_map = {s["song_id"]: s for s in songs}
        self.model = model
        self.system_prompt = build_parser_system_prompt(songs)
    def _validate_parse_result(self, obj: dict) -> tuple[ParseResult | None, list[str]]:
        errors = []
        try:
            parsed = ParseResult.model_validate(obj)
        except Exception as e:
            return None, [f"Pydantic schema error: {e}"]
        for idx, c in enumerate(parsed.constraints):
            if c.song_id not in self.song_map:
                errors.append(f"Constraint[{idx}]: song_id '{c.song_id}' does not exist in catalog.")
            else:
                c.song_name = self.song_map[c.song_id]["song_name"]
            if c.type == "relative_order":
                for ref_id in c.params.get("reference_song_ids", []):
                    if ref_id not in self.song_map:
                        errors.append(f"Constraint[{idx}]: reference_song_id '{ref_id}' does not exist in catalog.")
            elif c.type == "song_distance":
                ref_id = c.params.get("reference_song_id")
                if ref_id not in self.song_map:
                    errors.append(f"Constraint[{idx}]: reference_song_id '{ref_id}' does not exist in catalog.")
        return (parsed if not errors else None), errors
    def parse_remark(self, song_id: str, song_name: str, raw_remark: str, max_attempts: int = 3) -> dict:
        remark_clean = (raw_remark or "").strip()
        if remark_clean in NO_CONSTRAINT_WORDS:
            return {
                "ok": True,
                "fast_path": True,
                "attempts": 0,
                "elapsed_seconds": 0.0,
                "result": ParseResult(constraints=[]).model_dump(),
                "errors": [],
            }
        user_prompt = build_parser_user_prompt(song_id, song_name, remark_clean)
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        total_elapsed = 0.0
        last_errors = []
        for attempt in range(1, max_attempts + 1):
            call = call_llm(messages, model=self.model, max_tokens=1200)
            if not call["api_ok"]:
                return {
                    "ok": False, "fast_path": False, "attempts": attempt,
                    "elapsed_seconds": total_elapsed, "result": None,
                    "errors": [f"API error: {call['api_error']}"],
                }
            total_elapsed += call["elapsed_seconds"]
            obj, json_err = extract_json(call["raw_response"])
            if json_err:
                last_errors = [json_err]
            else:
                parsed, val_errors = self._validate_parse_result(obj)
                if parsed is not None:
                    return {
                        "ok": True, "fast_path": False, "attempts": attempt,
                        "elapsed_seconds": round(total_elapsed, 3),
                        "result": parsed.model_dump(), "errors": [],
                    }
                last_errors = val_errors
            # Repair loop: 回傳錯誤讓模型修正
            if attempt < max_attempts:
                feedback = "你的 JSON 輸出未通過驗證，錯誤如下：\n" + "\n".join(f"- {e}" for e in last_errors) + "\n請修正後重新輸出完整的純 JSON。"
                messages = messages + [
                    {"role": "assistant", "content": call["clean_text"]},
                    {"role": "user", "content": feedback},
                ]
        return {
            "ok": False, "fast_path": False, "attempts": max_attempts,
            "elapsed_seconds": round(total_elapsed, 3), "result": None,
            "errors": last_errors,
        }
if __name__ == "__main__":
    with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
        songs = json.load(f)
    with open(DATA_DIR / "raw_remarks.json", encoding="utf-8") as f:
        remarks = json.load(f)
    parser = ConstraintParser(songs)
    # 挑出最具代表性的 6 條複雜備註測試
    keywords = ["adrenaline", "實驗課", "中場前一首", "距離6首", "8.30", "20:00～20:30"]
    sample_remarks = [r for r in remarks if any(k in r["raw_remark"] for k in keywords)]
    for r in sample_remarks:
        print("=" * 70)
        print(f"[{r['song_id']}] {r['song_name']} | 備註: {r['raw_remark']}")
        out = parser.parse_remark(r["song_id"], r["song_name"], r["raw_remark"])
        print(f"  ok={out['ok']} | attempts={out['attempts']} | time={out['elapsed_seconds']}s")
        if out["ok"]:
            for c in out["result"]["constraints"]:
                print(f"    -> ({c['priority']:4s}) {c['type']:24s} | {c['params']}")
        else:
            print("  ERRORS:", out["errors"])
