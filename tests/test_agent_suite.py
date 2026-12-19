import json
import pytest
from config import DATA_DIR
from constraint_parser import ConstraintParser
from agent import DanceSchedulerAgent
from solver_interface import MockSolver
@pytest.fixture(scope="module")
def songs():
    with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
        return json.load(f)
@pytest.fixture(scope="module")
def parser(songs):
    return ConstraintParser(songs)
def test_time_window_evening_normalization(parser):
    out = parser.parse_remark("S39", "miss A - Bad Girl, Good Girl", "8:30-9:15之間")
    assert out["ok"]
    cs = out["result"]["constraints"]
    assert any(c["type"] == "time_window" and c["params"] == {"start_time": "20:30", "end_time": "21:15"} for c in cs)
def test_compound_time_and_intermission(parser):
    out = parser.parse_remark("S12", "BTS - 2.0", "七點半後到中場前")
    assert out["ok"]
    types = {c["type"] for c in out["result"]["constraints"]}
    assert "time_after" in types and "section_preference" in types
def test_chinese_alias_translation(parser):
    # 測試中文翻譯「腎上腺素」-> S52 (ATEEZ - Adrenaline) 與 loco -> S07 (ITZY - LOCO)
    out = parser.parse_remark("S32", "Girl's Day - Expectation", "希望在腎上腺素和loco之前")
    assert out["ok"]
    cs = out["result"]["constraints"]
    assert any(
        c["type"] == "relative_order"
        and c["params"]["relation"] == "before"
        and set(c["params"]["reference_song_ids"]) == {"S52", "S07"}
        for c in cs
    )
def test_position_bound(parser):
    out = parser.parse_remark("S20", "BTS - DNA", "希望在第 5 首前")
    assert out["ok"]
    cs = out["result"]["constraints"]
    assert any(c["type"] == "position_bound" and c["params"]["index"] == 5 for c in cs)
def test_song_distance(parser):
    out = parser.parse_remark("S03", "RIIZE - FAME", "想跟 DNA 隔 6 首以上")
    assert out["ok"]
    cs = out["result"]["constraints"]
    assert any(
        c["type"] == "song_distance"
        and c["params"]["reference_song_id"] == "S20"
        and c["params"]["min_gap"] == 6
        for c in cs
    )
def test_day_assignment(parser):
    out = parser.parse_remark("S06", "TWICE - Feel Special", "這組希望排在第二天表演")
    assert out["ok"]
    cs = out["result"]["constraints"]
    assert any(c["type"] == "day_assignment" and c["params"]["day"] == 2 for c in cs)
def test_unknown_song_triggers_clarification(parser):
    out = parser.parse_remark("S06", "TWICE - Feel Special", "想跟神秘未知曲目XYZ隔 6 首以上")
    assert out["ok"]
    assert out["result"]["needs_clarification"] is True
def test_agent_end_to_end_flow(songs):
    agent = DanceSchedulerAgent(catalog=songs, solver=MockSolver())
    # 1. 模糊需求應反問
    r1 = agent.chat("幫我把那首超炸的歌移到前面")
    assert r1["action_taken"] == "ask_clarification"
    assert r1["needs_clarification"] is True
    # 2. 固定初版排程流程（用前 3 條備註快速測試）
    sample_remarks = [
        {"song_id": "S30", "song_name": "IS:SUE - Super Luna", "raw_remark": "皆可"},
        {"song_id": "S06", "song_name": "TWICE - Feel Special", "raw_remark": "19:30後"},
    ]
    init_res = agent.run_initial_pipeline(sample_remarks)
    assert init_res["schedule"] is not None
    assert len(init_res["parsed_constraints"]) == 1
    # 3. 對話式微調
    r3 = agent.chat("幫我把 BTS - DNA 改到第 5 首前，其他盡量不要動")
    assert r3["action_taken"] == "adjust_schedule"
    assert r3["moved_count"] is not None and r3["moved_count"] > 0
    assert any(c["type"] == "position_bound" for c in r3["new_constraints"])
