import json
from typing import Any
from config import DATA_DIR, DEFAULT_SCHEDULE_CONFIG, PRIMARY_MODEL
from constraint_parser import ConstraintParser
from llm_client import call_llm, extract_json
from prompts.agent_prompt import EXPLAINER_SYSTEM_PROMPT, build_router_system_prompt
from schemas import AgentResponse, Constraint
from solver_interface import BaseSolver, MockSolver
class DanceSchedulerAgent:
    def __init__(
        self,
        catalog: list[dict],
        solver: BaseSolver | None = None,
        config: dict | None = None,
        model: str = PRIMARY_MODEL,
    ):
        self.catalog = catalog
        self.song_map = {s["song_id"]: s for s in catalog}
        self.solver = solver or MockSolver()
        self.config = dict(config or DEFAULT_SCHEDULE_CONFIG)
        self.model = model
        self.parser = ConstraintParser(catalog, model=model)
        self.router_system = build_router_system_prompt(catalog)
        self.constraints: list[dict] = []
        self.current_schedule: list[dict] | None = None
        self.history: list[dict[str, str]] = []
        self._next_cid = 1
    def load_constraints(self, constraints: list[dict]) -> None:
        self.constraints = list(constraints)
        self._next_cid = len(self.constraints) + 1
    def parse_batch_remarks(self, remarks: list[dict]) -> dict[str, Any]:
        """供前端模組（C 部分）批次匯入 Excel 或 Google Sheets 備註使用"""
        all_constraints = []
        warnings = []
        for r in remarks:
            out = self.parser.parse_remark(r["song_id"], r["song_name"], r.get("raw_remark", ""))
            if out["ok"]:
                res = out["result"]
                for c in res["constraints"]:
                    c["constraint_id"] = f"C{self._next_cid:03d}"
                    self._next_cid += 1
                    all_constraints.append(c)
                if res["needs_clarification"]:
                    warnings.append(f"[{r['song_id']}] 需澄清：{res['clarification_question']}")
            else:
                warnings.append(f"[{r['song_id']}] 解析失敗：{out['errors']}")
        self.constraints.extend(all_constraints)
        return {"constraints": all_constraints, "warnings": warnings}

    def run_initial_pipeline(self, remarks: list[dict]) -> dict[str, Any]:
        """初版排程流程：批次解析備註、呼叫排程並產生摘要（供前端模組初版排程功能直接呼叫）"""
        parsed = self.parse_batch_remarks(remarks)
        tool_result = self.solver.generate_schedule(self.catalog, self.constraints, self.config)
        if tool_result.get("schedule"):
            self.current_schedule = tool_result["schedule"]
        reply_text = self._explain("請根據匯入的全部備註產生初版舞序", "generate_schedule", tool_result)
        return {
            "status": tool_result.get("status", "error"),
            "reply_text": reply_text,
            "parsed_constraints": parsed["constraints"],
            "parse_warnings": parsed["warnings"],
            "schedule": self.current_schedule,
            "conflicts": tool_result.get("conflicts", []),
            "soft_violations": tool_result.get("soft_violations", []),
        }

    def _route(self, user_message: str) -> dict[str, Any]:
        state_summary = {
            "total_songs": len(self.catalog),
            "active_constraints_count": len(self.constraints),
            "has_current_schedule": self.current_schedule is not None,
        }
        msgs = [{"role": "system", "content": self.router_system}]
        # 僅帶入最近 6 則對話避免 context 過長
        msgs.extend(self.history[-6:])
        msgs.append({
            "role": "user",
            "content": f"目前系統狀態：{json.dumps(state_summary, ensure_ascii=False)}\n幹部最新訊息：{user_message}",
        })
        call = call_llm(msgs, model=self.model, max_tokens=500)
        if not call["api_ok"]:
            return {"action": "error", "api_error": call["api_error"]}
        obj, err = extract_json(call["raw_response"])
        if err or not isinstance(obj, dict):
            return {"action": "explain_only", "target_song_id": None, "remark_to_parse": None}
        return obj
    def _explain(self, user_message: str, action: str, tool_result: dict[str, Any]) -> str:
        # 若排程很長，僅傳入摘要避免塞爆說明器上下文
        compact_result = dict(tool_result)
        for key in ("schedule", "new_schedule"):
            if isinstance(compact_result.get(key), list) and len(compact_result[key]) > 15:
                compact_result[key] = compact_result[key][:5] + [{"...": f"共 {len(compact_result[key])} 首"}]
        for key in ("conflicts", "hard_violations", "soft_violations"):
            if isinstance(compact_result.get(key), list) and len(compact_result[key]) > 10:
                total = len(compact_result[key])
                compact_result[key] = compact_result[key][:10] + [{"note": f"其餘 {total - 10} 條省略"}]
        msgs = [
            {"role": "system", "content": EXPLAINER_SYSTEM_PROMPT},
            {"role": "user", "content": (
                f"幹部訊息：{user_message}\n"
                f"執行動作：{action}\n"
                f"工具回傳結果 JSON：\n{json.dumps(compact_result, ensure_ascii=False, indent=2)}"
            )},
        ]
        call = call_llm(msgs, model=self.model, max_tokens=800)
        if call["api_ok"]:
            return call["clean_text"]
        return f"已完成動作 {action}，但回覆生成發生 API 錯誤：{call['api_error']}"
    def chat(self, user_message: str) -> dict[str, Any]:
        route = self._route(user_message)
        action = route.get("action", "explain_only")
        if action == "error":
            return AgentResponse(
                reply_text=f"API 連線失敗：{route.get('api_error')}",
                action_taken="error",
            ).model_dump()
        if action == "ask_clarification":
            q = route.get("clarification_question") or "請問您具體想調整哪一首歌曲及希望的時間/順序條件？"
            self.history.extend([{"role": "user", "content": user_message}, {"role": "assistant", "content": q}])
            return AgentResponse(
                reply_text=q,
                action_taken="ask_clarification",
                needs_clarification=True,
            ).model_dump()
        # 若有新條件需要解析
        newly_parsed: list[Constraint] = []
        remark_to_parse = route.get("remark_to_parse")
        target_sid = route.get("target_song_id")
        if remark_to_parse and target_sid and target_sid in self.song_map:
            sname = self.song_map[target_sid]["song_name"]
            p_out = self.parser.parse_remark(target_sid, sname, remark_to_parse)
            if not p_out["ok"]:
                msg = f"抱歉，無法解析您的條件「{remark_to_parse}」：{p_out['errors']}"
                return AgentResponse(reply_text=msg, action_taken="ask_clarification", needs_clarification=True).model_dump()
            res = p_out["result"]
            if res["needs_clarification"]:
                q = res["clarification_question"] or "請問這項條件對應的具體曲目或時間為何？"
                self.history.extend([{"role": "user", "content": user_message}, {"role": "assistant", "content": q}])
                return AgentResponse(reply_text=q, action_taken="ask_clarification", needs_clarification=True).model_dump()
            for c_dict in res["constraints"]:
                c_dict["constraint_id"] = f"C{self._next_cid:03d}"
                self._next_cid += 1
                self.constraints.append(c_dict)
                newly_parsed.append(Constraint.model_validate(c_dict))
        # 執行對應工具
        tool_result: dict[str, Any] = {}
        schedule_out = self.current_schedule
        diff_out = None
        moved_count = None
        if action == "generate_schedule":
            tool_result = self.solver.generate_schedule(self.catalog, self.constraints, self.config)
            if tool_result.get("schedule"):
                self.current_schedule = tool_result["schedule"]
                schedule_out = self.current_schedule
        elif action == "validate_schedule":
            if self.current_schedule is None:
                tool_result = {"valid": False, "message": "目前尚未產生任何舞序，無法進行驗證。"}
            else:
                tool_result = self.solver.validate_schedule(self.catalog, self.current_schedule, self.constraints, self.config)
        elif action == "adjust_schedule":
            if self.current_schedule is None:
                # 若尚未有舞序，改執行初次生成
                action = "generate_schedule"
                tool_result = self.solver.generate_schedule(self.catalog, self.constraints, self.config)
                if tool_result.get("schedule"):
                    self.current_schedule = tool_result["schedule"]
                    schedule_out = self.current_schedule
            else:
                tool_result = self.solver.adjust_schedule(self.catalog, self.current_schedule, self.constraints, self.config)
                diff_out = tool_result.get("diff")
                moved_count = tool_result.get("moved_count")
                if tool_result.get("status") == "ok" and tool_result.get("new_schedule"):
                    self.current_schedule = tool_result["new_schedule"]
                    schedule_out = self.current_schedule
        elif action == "parse_only":
            tool_result = {"parsed_constraints": [c.model_dump() for c in newly_parsed]}
        else:
            tool_result = {
                "active_constraints_count": len(self.constraints),
                "has_current_schedule": self.current_schedule is not None,
            }
        reply_text = self._explain(user_message, action, tool_result)
        self.history.extend([{"role": "user", "content": user_message}, {"role": "assistant", "content": reply_text}])
        return AgentResponse(
            reply_text=reply_text,
            action_taken=action,
            new_constraints=newly_parsed,
            schedule=schedule_out,
            diff=diff_out,
            moved_count=moved_count,
            needs_clarification=False,
        ).model_dump()
if __name__ == "__main__":
    with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
        songs = json.load(f)
    with open(DATA_DIR / "parsed_constraints.json", encoding="utf-8") as f:
        constraints = json.load(f)["constraints"]
    agent = DanceSchedulerAgent(catalog=songs, solver=MockSolver())
    agent.load_constraints(constraints)
    scenarios = [
        "幫我把那首很嗨的歌往前移",
        "請幫我產生初版舞序，並檢查有沒有衝突",
        "我想把 BTS - DNA 調到第 5 首之前，盡量少動其他歌",
    ]
    for q in scenarios:
        print("=" * 70)
        print("User:", q)
        res = agent.chat(q)
        print(f"Action: {res['action_taken']} | Clarify: {res['needs_clarification']} | Moved: {res['moved_count']}")
        if res["new_constraints"]:
            print("New constraints:", [(c["type"], c["params"]) for c in res["new_constraints"]])
        print("Reply:\n" + res["reply_text"])
