"""Shared, persistent application state for the JupyterLab/Gradio interface.

Run one service process per workspace file. Every browser uses the same instance;
the lock serializes writes, while per-song edit tokens prevent stale overwrites.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from config import DATA_DIR, DEFAULT_SCHEDULE_CONFIG
from real_solver import RealSolver


class UserInputError(ValueError):
    """An actionable input problem suitable for display in the UI."""


def default_agent_factory(catalog, solver, config):
    # Lazy import: viewing saved data and running the solver require no model API.
    from agent import DanceSchedulerAgent
    return DanceSchedulerAgent(catalog, solver=solver, config=config)


class SchedulerService:
    def __init__(self, data_dir: Path = DATA_DIR, agent_factory: Callable | None = None):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "workspace.json"
        self.lock = threading.RLock()
        self.solver = RealSolver()
        self.agent_factory = agent_factory or default_agent_factory
        if self.path.exists():
            try:
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
                if self.state.get("schema_version") != 1:
                    raise ValueError("不支援的儲存格式")
                for key in ("catalog", "remarks", "parsed_remarks", "base_constraints",
                            "chat_constraints", "config", "schedule", "messages", "revision"):
                    if key not in self.state:
                        raise ValueError(f"缺少欄位 {key}")
                self.state.setdefault("schedule_config", copy.deepcopy(self.state["config"]) if self.state["schedule"] else None)
            except (ValueError, OSError) as exc:
                raise RuntimeError(f"無法讀取 {self.path}，請先備份並修復檔案：{exc}") from exc
        else:
            self.state = self._seed()

    def _seed(self):
        catalog = json.loads((self.data_dir / "songs.json").read_text(encoding="utf-8"))
        raw = json.loads((self.data_dir / "raw_remarks.json").read_text(encoding="utf-8"))
        remarks = {s["song_id"]: "" for s in catalog}
        for row in raw:
            if row.get("song_id") in remarks:
                remarks[row["song_id"]] = row.get("raw_remark", "").strip()
        cache_path = self.data_dir / "parsed_constraints.json"
        cached = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        constraints = cached.get("constraints", [])
        # Only reuse a cached song if every constraint still matches its raw text.
        # The bundled cache also records successfully parsed no-constraint remarks.
        parsed = {}
        if cached.get("parsed_ok_count") == len(raw):
            parsed = dict(remarks)
        for c in constraints:
            sid = c.get("song_id")
            # Parser outputs may quote just one clause of a compound remark.
            if sid not in remarks or c.get("raw_remark", "").strip() not in remarks[sid]:
                parsed.pop(sid, None)
        return {
            "schema_version": 1, "revision": 0, "updated_at": None,
            "catalog": catalog, "remarks": remarks, "parsed_remarks": parsed,
            "base_constraints": constraints, "chat_constraints": [],
            "config": dict(DEFAULT_SCHEDULE_CONFIG), "schedule": [], "schedule_config": None, "messages": [],
            "diff": [], "validation": None, "last_message": "已載入專案資料，按「產生初版舞序」開始。",
            "last_attempt_conflicts": [],
        }

    @staticmethod
    def pending(state):
        return [sid for sid, text in state["remarks"].items()
                if state["parsed_remarks"].get(sid) != text]

    @staticmethod
    def constraints(state):
        rows = copy.deepcopy(state["base_constraints"] + state["chat_constraints"])
        for i, row in enumerate(rows, 1):
            row["constraint_id"] = f"C{i:03d}"
        return rows

    @staticmethod
    def config_pending(state):
        return bool(state["schedule"]) and state.get("schedule_config") != state["config"]

    @staticmethod
    def display_time(row):
        label = row.get("estimated_time", "—")
        offset = row.get("time_day_offset", 0)
        return f"{label}（次日）" if offset == 1 else f"{label}（+{offset} 日）" if offset else label

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.state)

    def _agent(self, state):
        agent = self.agent_factory(state["catalog"], self.solver, state["config"])
        agent.load_constraints(self.constraints(state))
        agent.current_schedule = copy.deepcopy(state["schedule"]) or None
        agent.history = copy.deepcopy(state["messages"][-6:])
        return agent

    def _commit(self, state, message):
        state["revision"] = self.state["revision"] + 1
        state["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        state["last_message"] = message
        state["validation"] = self.solver.validate_schedule(
            state["catalog"], state["schedule"], self.constraints(state), state["config"]
        ) if state["schedule"] else None
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix="workspace.json.", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(state, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
        # Publish to readers only after the disk write succeeds.
        self.state = state
        return message

    def save_remark(self, song_id, text, expected_text):
        with self.lock:
            if song_id not in self.state["remarks"]:
                raise UserInputError("請先選擇一首歌曲。")
            text = str(text or "").strip()
            if len(text) > 4000:
                raise UserInputError("單曲備註請限制在 4,000 字內。")
            if self.state["remarks"][song_id] != expected_text:
                raise UserInputError("這首歌的備註已被其他裝置修改。請按「重新載入這首歌」後再編輯。")
            state = self.snapshot()
            state["remarks"][song_id] = text
            return self._commit(state, f"{song_id} 備註已儲存；下次排歌或檢查時會套用。")

    def _sync_remarks(self, state):
        dirty = self.pending(state)
        if not dirty:
            return []
        agent = self._agent(state)
        songs = {s["song_id"]: s for s in state["catalog"]}
        warnings = []
        for sid in dirty:
            out = agent.parser.parse_remark(sid, songs[sid]["song_name"], state["remarks"][sid])
            if not out.get("ok"):
                raise UserInputError(f"{sid} 備註解析失敗，尚未套用：{'；'.join(out.get('errors', []))}")
            result = out["result"]
            if result.get("needs_clarification"):
                raise UserInputError(f"{sid} 需要補充說明：{result.get('clarification_question') or '請提供明確時間或歌名。'}")
            # Replace this song's remark rules, retaining separate chat rules.
            state["base_constraints"] = [c for c in state["base_constraints"] if c["song_id"] != sid]
            state["base_constraints"].extend(result["constraints"])
            state["parsed_remarks"][sid] = state["remarks"][sid]
            warnings.extend(f"{sid}：{w}" for w in result.get("warnings", []))
        return warnings

    @staticmethod
    def _diff(old, new):
        before = {s["song_id"]: s for s in old}
        return [{"song_id": s["song_id"], "song_name": s["song_name"],
                 "old_index": before[s["song_id"]]["index"], "new_index": s["index"],
                 "old_day": before[s["song_id"]].get("day", 1), "new_day": s.get("day", 1)}
                for s in new if s["song_id"] in before and
                (s["index"], s.get("day", 1)) !=
                (before[s["song_id"]]["index"], before[s["song_id"]].get("day", 1))]

    def _adopt(self, state, candidate, reported_ok):
        if not candidate:
            return False
        valid = self.solver.validate_schedule(state["catalog"], candidate,
                                               self.constraints(state), state["config"])
        accepted = reported_ok and valid["valid"]
        if accepted or not state["schedule"]:
            state["diff"] = self._diff(state["schedule"], candidate)
            state["schedule"] = candidate
            state["schedule_config"] = copy.deepcopy(state["config"])
        else:
            state["diff"] = []
        return accepted

    def run(self, action):
        with self.lock:
            state = self.snapshot()
            warnings = self._sync_remarks(state)
            cons = self.constraints(state)
            if action == "validate":
                if not state["schedule"]:
                    raise UserInputError("尚未產生舞序，請先按「產生初版舞序」。")
                if self.config_pending(state):
                    raise UserInputError("演出設定已變更，請先重新產生舞序，讓時間與分天安排套用新設定。")
                result = self.solver.validate_schedule(state["catalog"], state["schedule"], cons, state["config"])
                message = (f"檢查完成：{len(result['hard_violations'])} 項硬性衝突，"
                           f"{len(result['soft_violations'])} 項偏好未滿足。")
                state["last_attempt_conflicts"] = []
            else:
                if action not in ("generate", "adjust"):
                    raise ValueError(f"Unknown action: {action}")
                if action == "adjust" and not state["schedule"]:
                    raise UserInputError("請先產生初版舞序，再進行微調。")
                if action == "generate":
                    result = self.solver.generate_schedule(state["catalog"], cons, state["config"])
                    candidate = result.get("schedule")
                else:
                    result = self.solver.adjust_schedule(state["catalog"], state["schedule"], cons, state["config"])
                    candidate = result.get("new_schedule")
                accepted = self._adopt(state, candidate, result.get("status") == "ok")
                state["last_attempt_conflicts"] = [] if accepted else result.get("conflicts", [])
                if accepted:
                    message = (f"{'初版舞序已產生' if action == 'generate' else '微調已套用'}："
                               f"{len(state['schedule'])} 首，硬性衝突 0 項，"
                               f"偏好未滿足 {len(result.get('soft_violations', []))} 項；"
                               f"本次異動 {len(state['diff'])} 首。")
                else:
                    message = "本次搜尋尚未找到符合全部硬性條件的舞序。已有舞序時保留原版本；首次結果標為待解決草稿。"
            if warnings:
                message += "\n解析提醒：" + "；".join(warnings)
            state["messages"].append({"role": "assistant", "content": message})
            return self._commit(state, message)

    def chat(self, message):
        message = str(message or "").strip()
        if not message:
            raise UserInputError("請輸入排歌需求。")
        if len(message) > 4000:
            raise UserInputError("每次需求請限制在 4,000 字內。")
        with self.lock:
            state = self.snapshot()
            if self.config_pending(state):
                raise UserInputError("演出設定已變更，請先按「產生初版舞序」或「依目前條件微調」，再使用 AI 對話。")
            warnings = self._sync_remarks(state)
            agent = self._agent(state)
            result = agent.chat(message)
            if result.get("action_taken") == "error":
                raise UserInputError(result["reply_text"])
            state["chat_constraints"].extend(result.get("new_constraints", []))
            candidate = result.get("schedule")
            if candidate and result.get("action_taken") in ("generate_schedule", "adjust_schedule"):
                valid = self.solver.validate_schedule(state["catalog"], candidate,
                                                       self.constraints(state), state["config"])
                accepted = self._adopt(state, candidate, valid["valid"])
                state["last_attempt_conflicts"] = [] if accepted else valid["hard_violations"]
            else:
                state["diff"] = []
            reply = result.get("reply_text", "處理完成。")
            if warnings:
                reply += "\n解析提醒：" + "；".join(warnings)
            state["messages"].extend([{"role": "user", "content": message}, {"role": "assistant", "content": reply}])
            return self._commit(state, reply)

    def save_config(self, start, avg, transition, gap, after, rest, days, expected_config):
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(start).strip()):
            raise UserInputError("開演時間請使用 24 小時制 HH:MM，例如 19:00。")
        try:
            values = [float(x) for x in (avg, transition, gap, after, rest, days)]
            import math
            if not all(math.isfinite(x) for x in values):
                raise ValueError
            avg, transition, gap, after, rest, days = values
            if not (0 < avg <= 60 and 0 <= transition <= 60 and 0 <= rest <= 180
                    and gap.is_integer() and 0 <= gap <= 53 and after.is_integer()
                    and 0 <= after <= len(self.state["catalog"]) and days in (1, 2)):
                raise ValueError
        except (TypeError, ValueError):
            raise UserInputError("請檢查參數範圍；間隔首數、中場位置及天數必須是整數。") from None
        with self.lock:
            if self.state["config"] != expected_config:
                raise UserInputError("設定已被其他裝置更新，請先重新載入設定。")
            state = self.snapshot()
            state["config"].update(start_time=start.strip(), avg_song_minutes=avg,
                                   transition_minutes=transition, default_min_gap=int(gap),
                                   intermission_after_index=int(after), intermission_minutes=rest, days=int(days))
            return self._commit(state, "演出設定已儲存。請重新產生舞序，讓時間與分天安排套用新設定。")

    def clear_chat_constraints(self):
        with self.lock:
            state = self.snapshot()
            state["chat_constraints"] = []
            state["messages"] = []
            state["diff"] = []
            state["last_attempt_conflicts"] = []
            return self._commit(state, "已清除對話新增條件與對話紀錄；各曲備註條件仍保留。可重新產生或微調舞序。")

    def export_excel(self):
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        with self.lock:
            state = self.snapshot()
        if not state["schedule"]:
            raise UserInputError("請先產生舞序，再匯出 Excel。")
        wb = Workbook()
        ws = wb.active
        ws.title = "舞序"
        pending = self.pending(state)
        validation = state.get("validation") or {}
        label = ("設定待重排" if self.config_pending(state) else "備註待套用" if pending
                 else "已通過硬性檢查" if validation.get("valid") else "待解決草稿")
        ws.append(["版本狀態", label, "版本", state["revision"], "儲存時間", state["updated_at"]])
        ws.append(["天數", "舞序", "預計時間", "歌曲編號", "歌曲", "負責人", "成員", "補充說明"])
        catalog = {s["song_id"]: s for s in state["catalog"]}
        for row in state["schedule"]:
            song = catalog[row["song_id"]]
            ws.append([row.get("day", 1), row["index"], self.display_time(row), row["song_id"],
                       row["song_name"], song.get("leader"), "、".join(song["members"]), state["remarks"][row["song_id"]]])
        rules = wb.create_sheet("條件")
        rules.append(["來源", "歌曲編號", "類型", "優先級", "參數", "原始說明"])
        for source, rows in (("單曲備註", state["base_constraints"]), ("AI 對話", state["chat_constraints"])):
            for c in rows:
                rules.append([source, c["song_id"], c["type"], c["priority"],
                              json.dumps(c["params"], ensure_ascii=False), c.get("raw_remark", "")])
        issues = wb.create_sheet("檢查結果")
        issues.append(["類別", "說明"])
        if self.config_pending(state):
            issues.append(["設定待重排", "表列時間與分天安排屬於上次排程，請重新產生舞序。"])
        for sid in pending:
            issues.append(["備註待套用", sid])
        for key, category in (("hard_violations", "硬性衝突"), ("soft_violations", "偏好未滿足")):
            for row in validation.get(key, []):
                issues.append([category, row.get("message", str(row))])
        diff = wb.create_sheet("本次異動")
        diff.append(["歌曲", "原天數", "原舞序", "新天數", "新舞序"])
        for row in state["diff"]:
            diff.append([row["song_name"], row.get("old_day", 1), row["old_index"], row.get("new_day", 1), row["new_index"]])
        for sheet in wb:
            sheet.freeze_panes = "A3" if sheet == ws else "A2"
            sheet.auto_filter.ref = f"A2:H{sheet.max_row}" if sheet == ws else sheet.dimensions
            for row in sheet:
                for cell in row:
                    # User-authored remarks must remain text, never Excel formulas.
                    if cell.data_type == "f":
                        cell.data_type = "s"
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
            for cell in sheet[2 if sheet == ws else 1]:
                cell.fill = PatternFill("solid", fgColor="152C45")
                cell.font = Font(color="FFFFFF", bold=True)
            for column in sheet.columns:
                sheet.column_dimensions[column[0].column_letter].width = min(65, max(14, max(len(str(c.value or "")) for c in column) * 1.3))
        directory = self.data_dir / "exports"
        directory.mkdir(parents=True, exist_ok=True)
        fd, filename = tempfile.mkstemp(prefix=f"舞序_v{state['revision']}_", suffix=".xlsx", dir=directory)
        os.close(fd)
        wb.save(filename)
        wb.close()
        return filename
