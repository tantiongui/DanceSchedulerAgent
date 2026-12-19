from abc import ABC, abstractmethod
from typing import Any
def hhmm_to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)
def min_to_hhmm(total_min: int) -> str:
    h = (total_min // 60) % 24
    m = total_min % 60
    return f"{h:02d}:{m:02d}"
class BaseSolver(ABC):
    """排程與微調模組（B 部分）須實作以下三個介面"""
    @abstractmethod
    def generate_schedule(self, catalog: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        pass
    @abstractmethod
    def validate_schedule(self, catalog: list[dict], schedule: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        pass
    @abstractmethod
    def adjust_schedule(self, catalog: list[dict], current_schedule: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        pass
class MockSolver(BaseSolver):
    """開發與整合測試用的 Mock 排程器（內含真實可用的基礎驗證器）"""
    def _annotate_schedule(self, song_list: list[dict], config: dict) -> list[dict]:
        start_min = hhmm_to_min(config.get("start_time", "18:30"))
        avg_min = float(config.get("avg_song_minutes", 4.0))
        intermission_idx = int(config.get("intermission_after_index", 25))
        intermission_min = float(config.get("intermission_minutes", 15.0))
        annotated = []
        elapsed = 0.0
        for idx, s in enumerate(song_list, 1):
            est_time = min_to_hhmm(int(start_min + elapsed))
            annotated.append({
                "index": idx,
                "song_id": s["song_id"],
                "song_name": s["song_name"],
                "day": s.get("day", 1),
                "estimated_time": est_time,
                "section": "first_half" if idx <= intermission_idx else "second_half",
            })
            elapsed += avg_min
            if idx == intermission_idx:
                elapsed += intermission_min
        return annotated
    def validate_schedule(self, catalog: list[dict], schedule: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        song_map = {s["song_id"]: s for s in catalog}
        pos_map = {item["song_id"]: item for item in schedule}
        intermission_idx = int(config.get("intermission_after_index", 25))
        default_gap = int(config.get("default_min_gap", 4))
        hard_violations = []
        soft_violations = []
        # 1. 檢查成員休息間隔
        gap_overrides = {}
        for c in constraints:
            if c["type"] == "member_min_gap_override":
                gap_overrides[c["song_id"]] = max(gap_overrides.get(c["song_id"], default_gap), c["params"]["min_gap"])
        member_appearances: dict[str, list[tuple[int, str]]] = {}
        for item in schedule:
            s = song_map.get(item["song_id"])
            if not s:
                continue
            for m in s.get("members", []):
                member_appearances.setdefault(m, []).append((item["index"], item["song_id"]))
        member_gap_report = []
        for m, apps in member_appearances.items():
            apps.sort()
            for (idx1, sid1), (idx2, sid2) in zip(apps, apps[1:]):
                gap = idx2 - idx1 - 1
                req_gap = max(gap_overrides.get(sid1, default_gap), gap_overrides.get(sid2, default_gap))
                if gap < req_gap:
                    msg = f"成員「{m}」在 {sid1}(#{idx1}) 與 {sid2}(#{idx2}) 間隔僅 {gap} 首（需 >= {req_gap} 首）"
                    member_gap_report.append(msg)
                    hard_violations.append({"type": "member_gap", "message": msg, "song_ids": [sid1, sid2]})
        # 2. 檢查每條結構化約束
        for c in constraints:
            sid = c["song_id"]
            item = pos_map.get(sid)
            if not item:
                continue
            idx = item["index"]
            est_m = hhmm_to_min(item["estimated_time"])
            t = c["type"]
            p = c["params"]
            violated = False
            msg = ""
            if t == "time_after":
                req_m = hhmm_to_min(p["time"])
                if est_m < req_m:
                    violated = True
                    msg = f"{sid} ({c['song_name']}) 預計時間 {item['estimated_time']} 早於限制 {p['time']}"
            elif t == "time_before":
                req_m = hhmm_to_min(p["time"])
                if est_m > req_m:
                    violated = True
                    msg = f"{sid} ({c['song_name']}) 預計時間 {item['estimated_time']} 晚於限制 {p['time']}"
            elif t == "time_window":
                s_m, e_m = hhmm_to_min(p["start_time"]), hhmm_to_min(p["end_time"])
                if not (s_m <= est_m <= e_m):
                    violated = True
                    msg = f"{sid} ({c['song_name']}) 預計時間 {item['estimated_time']} 不在 {p['start_time']}~{p['end_time']} 區間"
            elif t == "relative_order":
                rel = p["relation"]
                for ref_id in p["reference_song_ids"]:
                    ref_item = pos_map.get(ref_id)
                    if not ref_item:
                        continue
                    if rel == "before" and idx >= ref_item["index"]:
                        violated = True
                        msg = f"{sid}(#{idx}) 應在 {ref_id}(#{ref_item['index']}) 之前"
                    elif rel == "after" and idx <= ref_item["index"]:
                        violated = True
                        msg = f"{sid}(#{idx}) 應在 {ref_id}(#{ref_item['index']}) 之後"
            elif t == "section_preference":
                sec = p["section"]
                if sec in ("first_half", "first_half_late", "first_half_last", "before_intermission") and idx > intermission_idx:
                    violated = True
                    msg = f"{sid}(#{idx}) 應在上半場/中場前（<= #{intermission_idx}）"
                elif sec in ("second_half", "second_half_early") and idx <= intermission_idx:
                    violated = True
                    msg = f"{sid}(#{idx}) 應在下半場（> #{intermission_idx}）"
            elif t == "position_bound":
                op, target_idx = p["operator"], p["index"]
                ok = (op == "<=" and idx <= target_idx) or (op == ">=" and idx >= target_idx) or (op == "==" and idx == target_idx)
                if not ok:
                    violated = True
                    msg = f"{sid}(#{idx}) 不符合位置限制 {op} #{target_idx}"
            elif t == "song_distance":
                ref_item = pos_map.get(p["reference_song_id"])
                if ref_item:
                    gap = abs(idx - ref_item["index"]) - 1
                    if gap < p["min_gap"]:
                        violated = True
                        msg = f"{sid}(#{idx}) 與 {p['reference_song_id']}(#{ref_item['index']}) 僅隔 {gap} 首（需 >= {p['min_gap']}）"
            if violated:
                rec = {"constraint_id": c.get("constraint_id"), "type": t, "song_id": sid, "message": msg}
                if c["priority"] == "hard":
                    hard_violations.append(rec)
                else:
                    soft_violations.append(rec)
        return {
            "valid": len(hard_violations) == 0,
            "hard_violations": hard_violations,
            "soft_violations": soft_violations,
            "member_gap_report": member_gap_report,
        }
    def generate_schedule(self, catalog: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        # Mock: 依原始順序排定並執行驗證（正式版本由排程演算法模組（B 部分）進行最佳化）
        schedule = self._annotate_schedule(catalog, config)
        val = self.validate_schedule(catalog, schedule, constraints, config)
        return {
            "status": "ok" if val["valid"] else "infeasible",
            "schedule": schedule,
            "soft_violations": val["soft_violations"],
            "conflicts": val["hard_violations"],
        }
    def adjust_schedule(self, catalog: list[dict], current_schedule: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        # Mock: 示範針對最後一條新加入的 position_bound / time_after 移動單一曲目並計算 diff
        song_map = {s["song_id"]: s for s in catalog}
        ordered_ids = [item["song_id"] for item in current_schedule]
        old_pos = {sid: i + 1 for i, sid in enumerate(ordered_ids)}
        # 簡單模擬：若最後一條約束有指定 position_bound 或 time_after，將該歌往後/往前移
        if constraints:
            last_c = constraints[-1]
            sid = last_c["song_id"]
            if sid in ordered_ids:
                ordered_ids.remove(sid)
                if last_c["type"] == "position_bound":
                    target = max(0, min(len(ordered_ids), last_c["params"]["index"] - 1))
                    ordered_ids.insert(target, sid)
                elif last_c["type"] == "time_after":
                    ordered_ids.append(sid)  # Mock 示範移到後段
                else:
                    ordered_ids.insert(old_pos[sid] - 1, sid)
        new_songs = [song_map[sid] for sid in ordered_ids]
        new_schedule = self._annotate_schedule(new_songs, config)
        diff = []
        for item in new_schedule:
            sid = item["song_id"]
            if old_pos[sid] != item["index"]:
                diff.append({
                    "song_id": sid,
                    "song_name": item["song_name"],
                    "old_index": old_pos[sid],
                    "new_index": item["index"],
                })
        val = self.validate_schedule(catalog, new_schedule, constraints, config)
        return {
            "status": "ok" if val["valid"] else "infeasible",
            "new_schedule": new_schedule,
            "moved_count": len(diff),
            "diff": diff,
            "soft_violations": val["soft_violations"],
            "conflicts": val["hard_violations"],
        }
if __name__ == "__main__":
    import json
    from config import DATA_DIR, DEFAULT_SCHEDULE_CONFIG
    with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
        songs = json.load(f)
    with open(DATA_DIR / "parsed_constraints.json", encoding="utf-8") as f:
        constraints = json.load(f)["constraints"]
    solver = MockSolver()
    res = solver.generate_schedule(songs, constraints, DEFAULT_SCHEDULE_CONFIG)
    print("Mock generate status:", res["status"])
    print("Hard conflicts count on unoptimized order:", len(res["conflicts"]))
    for c in res["conflicts"][:5]:
        print("  -", c["message"])
