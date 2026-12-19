"""UI integration tests. No live LLM or public share link is required."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui_service import SchedulerService, UserInputError, default_agent_factory


def rule(sid="S01", time="20:00"):
    return {"song_id": sid, "song_name": f"Song {sid}", "type": "time_after",
            "priority": "hard", "params": {"time": time}, "raw_remark": time}


class FakeAgent:
    def __init__(self, catalog, solver, config):
        self.catalog, self.solver, self.config = catalog, solver, config
        self.constraints = []
        self.parser = SimpleNamespace(parse_remark=self.parse)
        self.current_schedule = None
        self.history = []

    def load_constraints(self, rows):
        self.constraints = rows

    def parse(self, sid, name, text):
        if text == "ERROR":
            return {"ok": False, "errors": ["模型離線"]}
        if text == "CLARIFY":
            return {"ok": True, "result": {"needs_clarification": True, "clarification_question": "請問幾點？"}}
        rows = [] if not text else [dict(rule(sid, text), song_name=name)]
        return {"ok": True, "result": {"constraints": rows, "needs_clarification": False, "warnings": []}}

    def chat(self, message):
        return {"action_taken": "parse_only", "new_constraints": [rule("S02", "20:30")],
                "reply_text": "條件已加入。", "schedule": self.current_schedule}


@pytest.fixture
def service(tmp_path):
    songs = [{"song_id": f"S{i:02}", "song_name": f"Song S{i:02}", "members": [f"Member {i}"],
              "leader": f"Member {i}", "duration_sec": 240, "day": 1} for i in range(1, 4)]
    remarks = [{"song_id": s["song_id"], "song_name": s["song_name"], "raw_remark": ""} for s in songs]
    for filename, data in (("songs.json", songs), ("raw_remarks.json", remarks),
                           ("parsed_constraints.json", {"constraints": [], "parsed_ok_count": 3})):
        (tmp_path / filename).write_text(json.dumps(data), encoding="utf-8")
    result = SchedulerService(tmp_path, agent_factory=FakeAgent)
    result.state["config"].update(default_min_gap=0, search_iterations=100, intermission_after_index=0)
    return result


def test_saved_remark_survives_restart_and_originals_unchanged(service):
    original = (service.data_dir / "raw_remarks.json").read_bytes()
    service.save_remark("S01", "20:00", "")
    restored = SchedulerService(service.data_dir, agent_factory=FakeAgent)
    assert restored.snapshot()["remarks"]["S01"] == "20:00"
    assert restored.snapshot()["revision"] == 1
    assert (service.data_dir / "raw_remarks.json").read_bytes() == original


def test_stale_editor_cannot_overwrite_other_device(service):
    service.save_remark("S01", "20:00", "")
    with pytest.raises(UserInputError, match="其他裝置"):
        service.save_remark("S01", "21:00", "")
    assert service.snapshot()["remarks"]["S01"] == "20:00"


def test_concurrent_edit_has_one_winner(service):
    def save(text):
        try:
            service.save_remark("S01", text, "")
            return True
        except UserInputError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, ["20:00", "21:00"])) == [False, True]


def test_edit_replaces_old_remark_rules_but_keeps_chat_rules(service):
    service.state["base_constraints"] = [rule()]
    service.state["chat_constraints"] = [rule("S01", "20:30")]
    service.save_remark("S01", "21:00", "")
    service.run("generate")
    state = service.snapshot()
    assert [c["params"]["time"] for c in state["base_constraints"]] == ["21:00"]
    assert state["chat_constraints"][0]["params"]["time"] == "20:30"
    assert service.pending(state) == []


def test_empty_remark_removes_old_rules(service):
    service.state["remarks"]["S01"] = "20:00"
    service.state["parsed_remarks"]["S01"] = "20:00"
    service.state["base_constraints"] = [rule()]
    service.save_remark("S01", "", "20:00")
    service.run("generate")
    assert service.snapshot()["base_constraints"] == []


@pytest.mark.parametrize("text,expected", [("ERROR", "解析失敗"), ("CLARIFY", "需要補充")])
def test_failed_parse_keeps_saved_note_and_existing_constraints(service, text, expected):
    service.state["base_constraints"] = [rule()]
    service.save_remark("S01", text, "")
    before = service.snapshot()
    with pytest.raises(UserInputError, match=expected):
        service.run("generate")
    assert service.snapshot() == before
    assert service.pending(service.snapshot()) == ["S01"]


def test_batch_parse_rolls_back_all_rules_if_one_fails(service):
    service.save_remark("S01", "20:00", "")
    service.save_remark("S02", "ERROR", "")
    before = service.snapshot()
    with pytest.raises(UserInputError):
        service.run("generate")
    assert service.snapshot() == before


def test_generate_with_cache_uses_real_solver_without_llm(service):
    def no_llm(*args):
        raise AssertionError("Should use cached remarks without creating an Agent")
    service.agent_factory = no_llm
    service.run("generate")
    state = service.snapshot()
    assert {s["song_id"] for s in state["schedule"]} == {"S01", "S02", "S03"}
    assert state["validation"]["valid"]


def test_unsuccessful_adjustment_keeps_existing_schedule(service, monkeypatch):
    service.run("generate")
    previous = service.snapshot()["schedule"]
    monkeypatch.setattr(service.solver, "adjust_schedule", lambda *args: {
        "status": "infeasible", "new_schedule": list(reversed(previous)),
        "conflicts": [{"message": "衝突"}]})
    service.run("adjust")
    assert service.snapshot()["schedule"] == previous
    assert service.snapshot()["last_attempt_conflicts"] == [{"message": "衝突"}]


def test_chat_conditions_and_messages_are_shared_and_persisted(service):
    service.chat("新增條件")
    state = SchedulerService(service.data_dir, agent_factory=FakeAgent).snapshot()
    assert len(state["chat_constraints"]) == 1
    assert state["messages"][0] == {"role": "user", "content": "新增條件"}
    assert state["messages"][1]["content"] == "條件已加入。"


def test_disk_write_failure_does_not_publish_in_memory_state(service, monkeypatch):
    before = service.snapshot()
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr("ui_service.os.replace", fail)
    with pytest.raises(OSError):
        service.save_remark("S01", "20:00", "")
    assert service.snapshot() == before


@pytest.mark.parametrize("start,avg,gap,days", [("8:00", 4, 0, 1), ("19:00", 0, 0, 1),
                                               ("19:00", 4, 1.5, 1), ("19:00", 4, 0, 3)])
def test_invalid_settings_are_rejected(service, start, avg, gap, days):
    with pytest.raises(UserInputError):
        service.save_config(start, avg, 0, gap, 0, 10, days, service.snapshot()["config"])


def test_stale_settings_cannot_overwrite(service):
    old = service.snapshot()["config"]
    service.save_config("20:00", 4, 0, 0, 0, 10, 1, old)
    with pytest.raises(UserInputError, match="其他裝置"):
        service.save_config("21:00", 4, 0, 0, 0, 10, 1, old)


def test_changed_timing_is_pending_until_schedule_is_rebuilt(service):
    service.run("generate")
    old = service.snapshot()["config"]
    service.save_config("20:00", 4, 0, 0, 0, 10, 1, old)
    assert service.config_pending(service.snapshot())
    with pytest.raises(UserInputError, match="重新產生舞序"):
        service.run("validate")
    service.run("generate")
    assert not service.config_pending(service.snapshot())
    assert service.snapshot()["schedule"][0]["estimated_time"] == "20:00"


def test_clear_chat_rules_does_not_remove_remarks(service):
    service.state["base_constraints"] = [rule()]
    service.state["chat_constraints"] = [rule("S02")]
    service.clear_chat_constraints()
    assert service.snapshot()["base_constraints"] == [rule()]
    assert service.snapshot()["chat_constraints"] == []


def test_export_includes_draft_status_and_literal_user_text(service):
    from openpyxl import load_workbook
    service.run("generate")
    service.save_remark("S01", '=HYPERLINK("https://example.com")', "")
    filename = service.export_excel()
    wb = load_workbook(filename)
    assert wb["舞序"]["B1"].value == "備註待套用"
    assert wb["舞序"]["H3"].data_type == "s"
    assert wb["舞序"]["H3"].value.startswith("=HYPERLINK")
    assert set(wb.sheetnames) == {"舞序", "條件", "檢查結果", "本次異動"}
    wb.close()


def test_real_project_cache_has_no_pending_remarks():
    service = SchedulerService(ROOT / "data", agent_factory=FakeAgent)
    assert len(service.snapshot()["catalog"]) == 54
    assert service.pending(service.snapshot()) == []


def test_real_agent_parser_solver_and_service_connect_end_to_end(service, monkeypatch):
    """Use real Agent and parser; replace only the external model transport."""
    import agent as agent_module
    import constraint_parser
    service.run("generate")
    service.agent_factory = default_agent_factory
    route = {"action": "adjust_schedule", "target_song_id": "S03", "remark_to_parse": "需排第 1 首"}
    replies = iter([json.dumps(route, ensure_ascii=False), "已將 S03 排到第 1 首，其他異動見明細。"])
    def transport(*args, **kwargs):
        text = next(replies)
        return {"api_ok": True, "raw_response": text, "clean_text": text, "elapsed_seconds": 0}
    monkeypatch.setattr(agent_module, "call_llm", transport)
    parsed = {"constraints": [{"song_id": "S03", "song_name": "Song S03", "type": "position_bound",
                               "priority": "hard", "params": {"operator": "==", "index": 1},
                               "raw_remark": "需排第 1 首"}], "needs_clarification": False, "warnings": []}
    monkeypatch.setattr(constraint_parser, "call_llm", lambda *a, **k: {
        "api_ok": True, "raw_response": json.dumps(parsed), "clean_text": json.dumps(parsed), "elapsed_seconds": 0})
    service.chat("把 S03 排第 1 首")
    state = service.snapshot()
    assert state["schedule"][0]["song_id"] == "S03"
    assert state["validation"]["valid"]
    assert len(state["chat_constraints"]) == 1
    assert len(state["diff"]) >= 2
