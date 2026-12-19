"""B 部分排程器測試：python -m pytest -v tests/test_real_solver.py（不需要 LLM）"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import DATA_DIR, DEFAULT_SCHEDULE_CONFIG  # noqa: E402
from real_solver import RealSolver  # noqa: E402
from solver_interface import MockSolver, hhmm_to_min  # noqa: E402

SONGS = json.loads((DATA_DIR / "songs.json").read_text(encoding="utf-8"))
CONS = json.loads((DATA_DIR / "parsed_constraints.json").read_text(encoding="utf-8"))["constraints"]
SOLVER = RealSolver()


def cfg(**kw):
    c = dict(DEFAULT_SCHEDULE_CONFIG)
    c.update(kw)
    return c


def test_generate_no_hard_conflicts():
    res = SOLVER.generate_schedule(SONGS, CONS, cfg())
    assert res["status"] == "ok", res["conflicts"]
    ids = [it["song_id"] for it in res["schedule"]]
    assert sorted(ids) == sorted(s["song_id"] for s in SONGS)          # 每首歌剛好一次
    assert [it["index"] for it in res["schedule"]] == list(range(1, len(SONGS) + 1))
    # 用組員寫的 MockSolver 驗證器交叉檢查，也必須沒有硬性違規
    mock = MockSolver().validate_schedule(SONGS, res["schedule"], CONS, cfg())
    assert mock["valid"], mock["hard_violations"][:3]


def test_transition_minutes_changes_times():
    config = cfg(transition_minutes=1.5)
    res = SOLVER.generate_schedule(SONGS, CONS, config)
    assert res["status"] == "ok", res["conflicts"]
    times = [hhmm_to_min(it["estimated_time"]) for it in res["schedule"]]
    # 第 1→2 首間隔 = 4 + 1.5 分（四捨五入到分鐘）
    assert times[1] - times[0] in (5, 6)
    start = hhmm_to_min(config["start_time"])
    assert res["schedule"][0]["estimated_time"] == config["start_time"]
    last = res["schedule"][-1]
    absolute_last = times[-1] + last.get("time_day_offset", 0) * 24 * 60
    expected_elapsed = (len(SONGS) - 1) * (config["avg_song_minutes"] + 1.5) + config["intermission_minutes"]
    assert abs(absolute_last - start - expected_elapsed) <= 1


def test_time_after_remains_valid_across_midnight():
    songs = [{"song_id": "N1", "song_name": "Late", "members": []},
             {"song_id": "N2", "song_name": "After midnight", "members": []}]
    constraints = [{"song_id": "N2", "song_name": "After midnight", "type": "time_after",
                    "priority": "hard", "params": {"time": "23:55"}}]
    config = cfg(start_time="23:55", avg_song_minutes=10, intermission_after_index=0)
    result = SOLVER.generate_schedule(songs, constraints, config)
    assert result["status"] == "ok"
    assert result["schedule"][1]["estimated_time"] == "00:05"
    assert result["schedule"][1]["time_day_offset"] == 1
    assert SOLVER.validate_schedule(songs, result["schedule"], constraints, config)["valid"]


def test_member_rest_minutes():
    # 成員至少休息 30 分鐘 → 4 分一首時至少要隔 7 首
    c = cfg(member_min_rest_minutes=30)
    res = SOLVER.generate_schedule(SONGS, CONS, c)
    sched = {it["song_id"]: it["index"] for it in res["schedule"]}
    members = {}
    for s in SONGS:
        for m in s["members"]:
            members.setdefault(m, []).append(sched[s["song_id"]])
    min_gap = min((b - a - 1) for v in members.values() for a, b in zip(sorted(v), sorted(v)[1:]))
    if res["status"] == "ok":
        assert min_gap >= 7


def test_validate_detects_violation():
    res = SOLVER.generate_schedule(SONGS, CONS, cfg())
    bad = [dict(it) for it in res["schedule"]]
    # 把要 20:30 後的 S49 硬換到第 1 首
    i49 = next(i for i, it in enumerate(bad) if it["song_id"] == "S49")
    bad[0]["song_id"], bad[i49]["song_id"] = bad[i49]["song_id"], bad[0]["song_id"]
    val = SOLVER.validate_schedule(SONGS, bad, CONS, cfg())
    assert not val["valid"]
    assert any(v.get("song_id") == "S49" for v in val["hard_violations"])


def test_adjust_minimal_change():
    c = cfg()
    base = SOLVER.generate_schedule(SONGS, CONS, c)["schedule"]
    pos = {it["song_id"]: it["index"] for it in base}
    # 新需求：把目前排在前面的 S08 改到 20:30 之後
    assert pos["S08"] < 26
    new_c = {"constraint_id": "C900", "song_id": "S08", "song_name": "IVE - LOVE DIVE",
             "type": "time_after", "priority": "hard", "params": {"time": "20:30"}, "raw_remark": "test"}
    res = SOLVER.adjust_schedule(SONGS, base, CONS + [new_c], c)
    assert res["status"] == "ok", res["conflicts"]
    new_pos = {it["song_id"]: it["index"] for it in res["new_schedule"]}
    assert new_pos["S08"] >= 28
    assert res["moved_count"] == len(res["diff"])
    assert res["moved_count"] <= 8, res["diff"]           # 只動少數幾首
    for d in res["diff"]:
        assert pos[d["song_id"]] == d["old_index"] and new_pos[d["song_id"]] == d["new_index"]


def test_adjust_without_new_constraint_changes_nothing():
    base = SOLVER.generate_schedule(SONGS, CONS, cfg())["schedule"]
    res = SOLVER.adjust_schedule(SONGS, base, CONS, cfg())
    assert res["moved_count"] == 0   # 原本就合法、沒有新條件 → 完全不動


def test_position_bound_and_song_distance():
    extra = [
        {"constraint_id": "C901", "song_id": "S16", "song_name": "", "type": "position_bound",
         "priority": "hard", "params": {"operator": "==", "index": 1}},
        {"constraint_id": "C902", "song_id": "S44", "song_name": "", "type": "song_distance",
         "priority": "hard", "params": {"reference_song_id": "S21", "min_gap": 10}},
    ]
    res = SOLVER.generate_schedule(SONGS, CONS + extra, cfg())
    assert res["status"] == "ok", res["conflicts"]
    pos = {it["song_id"]: it["index"] for it in res["schedule"]}
    assert pos["S16"] == 1
    assert abs(pos["S44"] - pos["S21"]) - 1 >= 10


def test_two_days():
    extra = [{"constraint_id": "C903", "song_id": "S01", "song_name": "", "type": "day_assignment",
              "priority": "hard", "params": {"day": 2}}]
    # 分兩天、每天 27 首時，18:30 開演到不了 20:30，所以這裡把開演改成 19:30
    res = SOLVER.generate_schedule(SONGS, CONS + extra, cfg(days=2, start_time="19:30"))
    days = {it["song_id"]: it["day"] for it in res["schedule"]}
    assert days["S01"] == 2
    assert {1, 2} == set(days.values())
    assert all("day_index" in it for it in res["schedule"])
    assert res["status"] == "ok", res["conflicts"]


def test_infeasible_reports_conflicts():
    # 兩首歌都要求是第 1 首 → 不可能
    extra = [
        {"constraint_id": f"C91{i}", "song_id": sid, "song_name": "", "type": "position_bound",
         "priority": "hard", "params": {"operator": "==", "index": 1}}
        for i, sid in enumerate(["S16", "S21"])
    ]
    res = SOLVER.generate_schedule(SONGS, CONS + extra, cfg(search_iterations=8000))
    assert res["status"] == "infeasible"
    assert res["conflicts"] and res["schedule"]
