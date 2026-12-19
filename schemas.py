import re
from typing import Any, Literal, Optional, Union
from pydantic import BaseModel, Field, field_validator, model_validator
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ConstraintType = Literal[
    "time_after",
    "time_before",
    "time_window",
    "relative_order",
    "section_preference",
    "position_bound",
    "song_distance",
    "member_min_gap_override",
    "day_assignment",
]
class Song(BaseModel):
    song_id: str
    song_name: str
    members: list[str]
    leader: Optional[str] = None
    duration_sec: int = 240
    day: int = 1
class Constraint(BaseModel):
    constraint_id: Optional[str] = None
    song_id: str
    song_name: str
    type: ConstraintType
    priority: Literal["hard", "soft"]
    params: dict[str, Any]
    raw_remark: str = ""
    reason: str = ""
    @model_validator(mode="after")
    def validate_params_by_type(self) -> "Constraint":
        t = self.type
        p = self.params
        if t in ("time_after", "time_before"):
            if "time" not in p or not isinstance(p["time"], str) or not TIME_RE.match(p["time"]):
                raise ValueError(f"{t} requires params.time in 24h HH:MM format, got {p}")
        elif t == "time_window":
            for k in ("start_time", "end_time"):
                if k not in p or not isinstance(p[k], str) or not TIME_RE.match(p[k]):
                    raise ValueError(f"time_window requires {k} in 24h HH:MM format, got {p}")
        elif t == "relative_order":
            if p.get("relation") not in ("before", "after"):
                raise ValueError(f"relative_order requires relation 'before'|'after', got {p}")
            refs = p.get("reference_song_ids")
            if not isinstance(refs, list) or not refs or not all(isinstance(x, str) for x in refs):
                raise ValueError(f"relative_order requires non-empty reference_song_ids list, got {p}")
        elif t == "section_preference":
            allowed = {
                "first_half", "first_half_late", "first_half_last",
                "second_half", "second_half_early", "before_intermission"
            }
            if p.get("section") not in allowed:
                raise ValueError(f"section_preference invalid section: {p}")
        elif t == "position_bound":
            if p.get("operator") not in ("<=", ">=", "==") or not isinstance(p.get("index"), int):
                raise ValueError(f"position_bound requires operator and int index, got {p}")
        elif t == "song_distance":
            if not isinstance(p.get("reference_song_id"), str) or not isinstance(p.get("min_gap"), int):
                raise ValueError(f"song_distance requires reference_song_id and int min_gap, got {p}")
        elif t == "member_min_gap_override":
            if not isinstance(p.get("min_gap"), int) or p["min_gap"] < 0:
                raise ValueError(f"member_min_gap_override requires non-negative int min_gap, got {p}")
        elif t == "day_assignment":
            if p.get("day") not in (1, 2):
                raise ValueError(f"day_assignment requires day 1 or 2, got {p}")
        return self
class ParseResult(BaseModel):
    constraints: list[Constraint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
class AgentResponse(BaseModel):
    reply_text: str
    action_taken: Literal[
        "generate_schedule",
        "validate_schedule",
        "adjust_schedule",
        "parse_only",
        "explain_only",
        "ask_clarification",
        "error",
    ]
    new_constraints: list[Constraint] = Field(default_factory=list)
    schedule: Optional[list[dict[str, Any]]] = None
    diff: Optional[list[dict[str, Any]]] = None
    moved_count: Optional[int] = None
    needs_clarification: bool = False
if __name__ == "__main__":
    # 1. 合法約束測試
    c_ok = Constraint(
        constraint_id="C001",
        song_id="S03",
        song_name="RIIZE - FAME",
        type="time_after",
        priority="hard",
        params={"time": "20:00"},
        raw_remark="需8:00後",
        reason="晚間時間限制"
    )
    print("Valid constraint OK:", c_ok.model_dump())
    # 2. 非法時間格式測試 (應該要攔截)
    try:
        Constraint(
            song_id="S03",
            song_name="RIIZE - FAME",
            type="time_after",
            priority="hard",
            params={"time": "8:00"},  # 缺前導0且未轉24小時制
        )
        print("FAIL: invalid time was not caught!")
    except Exception as e:
        print("Caught invalid time as expected:", str(e).splitlines()[0])
