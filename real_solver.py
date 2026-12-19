"""
B 部分：舞序排程與微調演算法（RealSolver）

用法：
    from real_solver import RealSolver
    agent = DanceSchedulerAgent(catalog=songs, solver=RealSolver())

可調整的 config 參數（沒給就用預設值）：
    start_time               開演時間 "HH:MM"                       預設 "18:30"
    avg_song_minutes         每首歌平均長度（分鐘）                   預設 4.0
    transition_minutes       每首歌之間的換場／休息時間（分鐘）       預設 0.0
    intermission_after_index 第幾首之後中場休息（每天各自計算）       預設 25
    intermission_minutes     中場休息長度（分鐘）                     預設 15.0
    default_min_gap          同一成員兩首歌之間至少要隔幾首           預設 4
    member_min_rest_minutes  （選用）同一成員至少休息幾分鐘，會自動換算成首數，
                             和 default_min_gap 取較嚴格者
    days                     演出天數 1 或 2                          預設 1
    day_sizes                （選用）每天幾首，例如 [27, 27]；沒給就平均分
    adjust_move_weight       微調時「動一首歌」的代價，越大越不願意動 預設 3.0
    adjust_old_soft_scale    微調時「原本就沒達成的軟性希望」的權重倍率 預設 0.05
                             （設 1.0 = 微調時也會順便修舊的軟性希望，但會動比較多首）
    random_seed              搜尋用的亂數種子（固定 → 結果可重現）    預設 42
    search_iterations        初版排程的搜尋步數                       預設 60000

時間計算方式（與 MockSolver 一致，只多了換場時間）：
    第 p 首開始時間 = 開演 + (p-1) × (平均歌長 + 換場時間) + (p 在中場後 ? 中場長度 : 0)
"""
from __future__ import annotations

import math
import random
from typing import Any

from solver_interface import BaseSolver, hhmm_to_min, min_to_hhmm

HARD_W = 1000.0     # 每條硬性違規的基本代價
HARD_MAG = 50.0     # 硬性違規每差一個位置的額外代價（給搜尋方向感）
SOFT_W = 10.0       # 每條軟性違規的基本代價
SOFT_MAG = 1.0      # 軟性違規每差一個位置的額外代價


# ----------------------------------------------------------------------------
# 設定與時間換算
# ----------------------------------------------------------------------------
class _Timing:
    """某一天的時間軸：位置 p (1-based) ↔ 開始時間（分鐘）。"""

    def __init__(self, config: dict, n_songs: int, multi_day: bool):
        self.start = hhmm_to_min(config.get("start_time", "18:30"))
        self.slot = float(config.get("avg_song_minutes", 4.0)) + float(config.get("transition_minutes", 0.0))
        self.inter_min = float(config.get("intermission_minutes", 15.0))
        self.n = n_songs
        inter = int(config.get("intermission_after_index", 25))
        if multi_day and "intermission_after_index_per_day" in config:
            inter = int(config["intermission_after_index_per_day"])
        elif multi_day:
            inter = min(inter, math.ceil(n_songs / 2))
        self.inter = max(0, min(inter, n_songs))

    def time_of(self, p: int) -> float:
        t = self.start + (p - 1) * self.slot
        if self.inter and p > self.inter:
            t += self.inter_min
        return t

    def hhmm(self, p: int) -> str:
        return min_to_hhmm(int(round(self.time_of(p))))

    def section(self, p: int) -> str:
        return "first_half" if (self.inter == 0 or p <= self.inter) else "second_half"

    # 把時間限制換算成可行位置範圍 [lo, hi]（可能是空範圍 lo > hi）
    def pos_range_after(self, hhmm: str) -> tuple[int, int]:
        t = hhmm_to_min(hhmm)
        lo = next((p for p in range(1, self.n + 1) if self.time_of(p) >= t - 1e-9), self.n + 1)
        return lo, self.n

    def pos_range_before(self, hhmm: str) -> tuple[int, int]:
        t = hhmm_to_min(hhmm)
        hi = max((p for p in range(1, self.n + 1) if self.time_of(p) <= t + 1e-9), default=0)
        return 1, hi

    def pos_range_window(self, s: str, e: str) -> tuple[int, int]:
        lo, _ = self.pos_range_after(s)
        _, hi = self.pos_range_before(e)
        return lo, hi

    def section_range(self, sec: str) -> tuple[int, int]:
        n, i = self.n, self.inter
        if i == 0:  # 沒有中場：前半／後半用一半切
            i = math.ceil(n / 2)
        if sec in ("first_half", "before_intermission"):
            return 1, i
        if sec == "first_half_late":
            return math.floor(i / 2) + 1, i
        if sec == "first_half_last":
            return i, i
        if sec == "second_half":
            return i + 1, n
        if sec == "second_half_early":
            return i + 1, i + math.ceil((n - i) / 2)
        return 1, n


def _member_gap(config: dict, timing: _Timing) -> int:
    gap = int(config.get("default_min_gap", 4))
    rest = config.get("member_min_rest_minutes")
    if rest is not None and timing.slot > 0:
        # 中間隔 g 首 → 兩支舞開始時間相差 (g+1) 個 slot；休息時間 = 相差 - 自己那首的長度
        song_len = float(config.get("avg_song_minutes", 4.0))
        need = math.ceil((float(rest) + song_len) / timing.slot) - 1
        gap = max(gap, need)
    return max(0, gap)


def _day_sizes(config: dict, n: int) -> list[int]:
    days = max(1, int(config.get("days", 1)))
    sizes = config.get("day_sizes")
    if sizes and len(sizes) == days and sum(sizes) == n:
        return [int(x) for x in sizes]
    base, extra = divmod(n, days)
    return [base + (1 if d < extra else 0) for d in range(days)]


class _Layout:
    """全域位置 g (1..N) ↔ (第幾天, 當天第幾首)。單天時 g 就是當天位置。"""

    def __init__(self, config: dict, n: int):
        self.sizes = _day_sizes(config, n)
        multi = len(self.sizes) > 1
        self.timings = [_Timing(config, k, multi) for k in self.sizes]
        self.offsets = [sum(self.sizes[:d]) for d in range(len(self.sizes))]
        self.day_of = [0] * (n + 1)
        self.local = [0] * (n + 1)
        for d, (off, k) in enumerate(zip(self.offsets, self.sizes)):
            for p in range(1, k + 1):
                self.day_of[off + p] = d + 1
                self.local[off + p] = p

    def intervals(self, local_range_fn, only_day: int | None = None) -> list[tuple[int, int]]:
        """把「當天位置範圍」轉成全域位置區間清單。"""
        out = []
        for d, (off, timing) in enumerate(zip(self.offsets, self.timings), 1):
            if only_day is not None and d != only_day:
                continue
            lo, hi = local_range_fn(timing)
            lo, hi = max(lo, 1), min(hi, timing.n)
            if lo <= hi:
                out.append((off + lo, off + hi))
        return out


# ----------------------------------------------------------------------------
# 成本模型：把所有約束變成「項」，每一項只依賴少數幾首歌，換位置時只重算相關的項
# ----------------------------------------------------------------------------
class _Model:
    def __init__(self, song_ids: list[str], catalog_map: dict, constraints: list[dict],
                 config: dict, orig_pos: dict[str, int] | None = None):
        self.ids = song_ids
        self.n = len(song_ids)
        self.idx = {sid: i for i, sid in enumerate(song_ids)}
        self.lay = lay = _Layout(config, self.n)
        self.terms: list[tuple] = []
        self.by_song: list[list[int]] = [[] for _ in range(self.n)]
        self.bounds = [[1, self.n] for _ in range(self.n)]  # 粗略硬性範圍，用於初始解

        hard_override: dict[str, int] = {}
        soft_override: dict[str, int] = {}
        for c in constraints:
            sid = c.get("song_id")
            if sid not in self.idx:
                continue
            s = self.idx[sid]
            t, p, hard = c["type"], c.get("params", {}), c.get("priority") == "hard"
            ivs = None
            if t == "time_after":
                ivs = lay.intervals(lambda tm: tm.pos_range_after(p["time"]))
            elif t == "time_before":
                ivs = lay.intervals(lambda tm: tm.pos_range_before(p["time"]))
            elif t == "time_window":
                ivs = lay.intervals(lambda tm: tm.pos_range_window(p["start_time"], p["end_time"]))
            elif t == "section_preference":
                ivs = lay.intervals(lambda tm: tm.section_range(p["section"]))
            elif t == "position_bound":
                op, k = p["operator"], int(p["index"])
                ivs = lay.intervals(lambda tm: {"<=": (1, k), ">=": (k, tm.n), "==": (k, k)}[op])
            elif t == "day_assignment":
                ivs = lay.intervals(lambda tm: (1, tm.n), only_day=int(p["day"]))
            elif t == "relative_order":
                for ref in p.get("reference_song_ids", []):
                    if ref in self.idx and ref != sid:
                        r = self.idx[ref]
                        self._add(("order", hard, s, r, p["relation"] == "before"), [s, r])
            elif t == "song_distance":
                ref = p.get("reference_song_id")
                if ref in self.idx and ref != sid:
                    r = self.idx[ref]
                    self._add(("dist", hard, s, r, int(p["min_gap"])), [s, r])
            elif t == "member_min_gap_override":
                d = hard_override if hard else soft_override
                d[sid] = max(d.get(sid, 0), int(p["min_gap"]))
            if ivs is not None:
                self._add(("range", hard, s, tuple(ivs)), [s])
                if hard and ivs:
                    self.bounds[s][0] = max(self.bounds[s][0], ivs[0][0])
                    self.bounds[s][1] = min(self.bounds[s][1], ivs[-1][1])

        # 成員間隔（只在同一天內計算）
        default_gap = _member_gap(config, lay.timings[0])
        for a in range(self.n):
            ma = set(catalog_map[song_ids[a]].get("members", []))
            for b in range(a + 1, self.n):
                if not ma & set(catalog_map[song_ids[b]].get("members", [])):
                    continue
                ia, ib = song_ids[a], song_ids[b]
                g_hard = max(default_gap, hard_override.get(ia, 0), hard_override.get(ib, 0))
                self._add(("gap", True, a, b, g_hard), [a, b])
                g_soft = max(soft_override.get(ia, 0), soft_override.get(ib, 0))
                if g_soft > g_hard:
                    self._add(("gap", False, a, b, g_soft), [a, b])

        # 微調模式：記錄原位置；原本就沒滿足的軟性希望降權，避免為了它們大搬家
        self.move_w = float(config.get("adjust_move_weight", 3.0))
        self.orig = None
        self.scale = [1.0] * len(self.terms)
        if orig_pos is not None:
            self.orig = [orig_pos.get(sid) for sid in song_ids]
            if all(o is not None for o in self.orig):
                for k, term in enumerate(self.terms):
                    if not term[1] and self.term_mag(term, self.orig) > 0:
                        self.scale[k] = float(config.get("adjust_old_soft_scale", 0.05))
            for s in range(self.n):
                self._add(("move", False, s), [s])
                self.scale.append(1.0)

    def _add(self, term, songs):
        k = len(self.terms)
        self.terms.append(term)
        for s in set(songs):
            self.by_song[s].append(k)

    # pos[s] = 歌曲 s 的全域位置（1-based）
    def term_cost(self, k: int, pos: list[int]) -> float:
        term = self.terms[k]
        if term[0] == "move":
            o = self.orig[term[2]]
            return 0.0 if o == pos[term[2]] else self.move_w
        mag = self.term_mag(term, pos)
        if mag <= 0:
            return 0.0
        c = (HARD_W + HARD_MAG * mag) if term[1] else (SOFT_W + SOFT_MAG * mag)
        return c * self.scale[k]

    def term_mag(self, term, pos) -> int:
        kind = term[0]
        if kind == "range":
            ivs = term[3]
            if not ivs:
                return self.n  # 完全沒有可行位置
            g = pos[term[2]]
            best = self.n
            for lo, hi in ivs:
                d = (lo - g) if g < lo else (g - hi) if g > hi else 0
                if d < best:
                    best = d
            return best
        if kind == "order":
            _, _, s, r, before = term
            return max(0, pos[s] - pos[r] + 1) if before else max(0, pos[r] - pos[s] + 1)
        if kind in ("dist", "gap"):
            _, _, a, b, g = term
            pa, pb = pos[a], pos[b]
            if pa is None or pb is None or self.lay.day_of[pa] != self.lay.day_of[pb]:
                return 0
            return max(0, g - (abs(pa - pb) - 1))
        return 0

    def total(self, pos) -> float:
        return sum(self.term_cost(k, pos) for k in range(len(self.terms)))

    def swap_delta(self, pos, a, b) -> float:
        ks = set(self.by_song[a]) | set(self.by_song[b])
        before = sum(self.term_cost(k, pos) for k in ks)
        pos[a], pos[b] = pos[b], pos[a]
        after = sum(self.term_cost(k, pos) for k in ks)
        pos[a], pos[b] = pos[b], pos[a]
        return after - before


def _positions(order, n: int) -> list[int]:
    pos = [0] * n
    for i, s in enumerate(order):
        pos[s] = i + 1
    return pos


def _greedy_swaps(model: _Model, order: list[int], max_steps: int = 60) -> list[int]:
    """最陡下降：每一步試所有兩兩交換，挑成本降最多的那組；沒有改善就停。"""
    n = model.n
    pos = _positions(order, n)
    for _ in range(max_steps):
        best_d, best_pair = -1e-9, None
        for a in range(n):
            for b in range(a + 1, n):
                d = model.swap_delta(pos, a, b)
                if d < best_d:
                    best_d, best_pair = d, (a, b)
        if best_pair is None:
            break
        a, b = best_pair
        pos[a], pos[b] = pos[b], pos[a]
    return sorted(range(n), key=lambda s: pos[s])


def _anneal(model: _Model, order: list[int], iters: int, rng: random.Random,
            t0: float, t1: float, insert_prob: float) -> list[int]:
    """模擬退火。order[i] = 第 i+1 個位置放哪首歌（model 內的索引）。"""
    n = model.n
    if n < 2:
        return order
    pos = [0] * n
    for i, s in enumerate(order):
        pos[s] = i + 1
    cur = model.total(pos)
    best, best_pos = cur, pos[:]
    for it in range(iters):
        if best == 0:
            break
        temp = t0 * (t1 / t0) ** (it / max(1, iters - 1))
        if rng.random() < insert_prob:
            # 把一首歌抽出來插到別的位置（會影響中間所有歌，算全部）
            order_now = sorted(range(n), key=lambda s: pos[s])
            i, j = rng.randrange(n), rng.randrange(n)
            if i == j:
                continue
            s = order_now.pop(i)
            order_now.insert(j, s)
            new_pos = [0] * n
            for k, x in enumerate(order_now):
                new_pos[x] = k + 1
            new = model.total(new_pos)
            d = new - cur
            if d <= 0 or rng.random() < math.exp(-d / temp):
                pos, cur = new_pos, new
        else:
            a, b = rng.randrange(n), rng.randrange(n)
            if a == b:
                continue
            d = model.swap_delta(pos, a, b)
            if d <= 0 or rng.random() < math.exp(-d / temp):
                pos[a], pos[b] = pos[b], pos[a]
                cur += d
        if cur < best - 1e-9:
            best, best_pos = cur, pos[:]
    return sorted(range(n), key=lambda s: best_pos[s])


# ----------------------------------------------------------------------------
# RealSolver
# ----------------------------------------------------------------------------
class RealSolver(BaseSolver):
    """B 部分正式排程器：初版排程、驗證、最少變動微調。"""

    # ---------- 輸出格式 ----------
    @staticmethod
    def _annotate(order: list[str], catalog_map, config) -> list[dict]:
        lay = _Layout(config, len(order))
        multi = len(lay.sizes) > 1
        out = []
        for g, sid in enumerate(order, 1):
            day, p = lay.day_of[g], lay.local[g]
            timing = lay.timings[day - 1]
            item = {
                "index": g,
                "song_id": sid,
                "song_name": catalog_map[sid]["song_name"],
                "day": day,
                "estimated_time": timing.hhmm(p),
                "section": timing.section(p),
            }
            day_offset = int(round(timing.time_of(p))) // (24 * 60)
            if day_offset:
                item["time_day_offset"] = day_offset
            if multi:
                item["day_index"] = p
            out.append(item)
        return out

    @staticmethod
    def _day_orders_from_schedule(schedule, catalog_map) -> dict[int, list[str]]:
        days: dict[int, list[tuple[int, str]]] = {}
        for item in schedule:
            if item.get("song_id") in catalog_map:
                days.setdefault(int(item.get("day", 1)), []).append((int(item["index"]), item["song_id"]))
        return {d: [sid for _, sid in sorted(v)] for d, v in days.items()}

    # ---------- 1. 初版排程 ----------
    def generate_schedule(self, catalog: list[dict], constraints: list[dict], config: dict) -> dict[str, Any]:
        catalog_map = {s["song_id"]: s for s in catalog}
        rng = random.Random(int(config.get("random_seed", 42)))
        iters = int(config.get("search_iterations", 60000))
        ids = [s["song_id"] for s in catalog]
        model = _Model(ids, catalog_map, constraints, config)
        # 初始解：依硬性範圍（最晚可排位置、最早可排位置）排序
        init = sorted(range(model.n), key=lambda s: (model.bounds[s][1], model.bounds[s][0], s))
        best_order, best_cost = None, float("inf")
        for restart in range(int(config.get("search_restarts", 3))):
            start = init if restart == 0 else rng.sample(range(model.n), model.n)
            order = _anneal(model, start, iters, rng, t0=200.0, t1=0.5, insert_prob=0.15)
            cost = model.total(_positions(order, model.n))
            if cost < best_cost:
                best_order, best_cost = order, cost
            if best_cost < HARD_W:  # 已經沒有硬性違規
                break
        schedule = self._annotate([ids[s] for s in best_order], catalog_map, config)
        val = self.validate_schedule(catalog, schedule, constraints, config)
        return {
            "status": "ok" if val["valid"] else "infeasible",
            "schedule": schedule,
            "soft_violations": val["soft_violations"],
            "conflicts": val["hard_violations"],
        }

    # ---------- 2. 驗證 ----------
    def validate_schedule(self, catalog: list[dict], schedule: list[dict], constraints: list[dict],
                          config: dict) -> dict[str, Any]:
        catalog_map = {s["song_id"]: s for s in catalog}
        day_orders = self._day_orders_from_schedule(schedule, catalog_map)
        multi = len(day_orders) > 1 or int(config.get("days", 1)) > 1
        hard, soft, gap_report = [], [], []

        # 位置、時間（優先用排程上寫的 estimated_time）
        where: dict[str, tuple[int, int, float, _Timing]] = {}
        given_time = {it["song_id"]: it.get("estimated_time") for it in schedule}
        global_idx = {it["song_id"]: int(it["index"]) for it in schedule}
        for day, seq in day_orders.items():
            timing = _Timing(config, len(seq), multi)
            for p, sid in enumerate(seq, 1):
                t = given_time.get(sid)
                expected = timing.time_of(p)
                actual = hhmm_to_min(t) if t else expected
                if t:
                    # Display times wrap at midnight; constraints use elapsed
                    # time from this performance day's start. Align a supplied
                    # HH:MM with the calendar day expected at this position.
                    actual += round((expected - actual) / (24 * 60)) * (24 * 60)
                where[sid] = (day, p, actual, timing)

        def label(sid):
            return f"{sid}(#{global_idx[sid]})"

        # 成員間隔
        hard_ov, soft_ov = {}, {}
        for c in constraints:
            if c.get("type") == "member_min_gap_override":
                d = hard_ov if c.get("priority") == "hard" else soft_ov
                d[c["song_id"]] = max(d.get(c["song_id"], 0), int(c["params"]["min_gap"]))
        for day, seq in day_orders.items():
            timing = _Timing(config, len(seq), multi)
            default_gap = _member_gap(config, timing)
            apps: dict[str, list[tuple[int, str]]] = {}
            for p, sid in enumerate(seq, 1):
                for m in catalog_map[sid].get("members", []):
                    apps.setdefault(m, []).append((p, sid))
            for m, lst in apps.items():
                for (p1, s1), (p2, s2) in zip(lst, lst[1:]):
                    gap = p2 - p1 - 1
                    need_h = max(default_gap, hard_ov.get(s1, 0), hard_ov.get(s2, 0))
                    need_s = max(soft_ov.get(s1, 0), soft_ov.get(s2, 0))
                    if gap < need_h:
                        msg = f"成員「{m}」在 {label(s1)} 與 {label(s2)} 之間只隔 {gap} 首（至少要 {need_h} 首）"
                        gap_report.append(msg)
                        hard.append({"type": "member_gap", "message": msg, "song_ids": [s1, s2]})
                    elif gap < need_s:
                        cid = next((c.get("constraint_id") for c in constraints
                                    if c.get("type") == "member_min_gap_override" and c["song_id"] in (s1, s2)), None)
                        soft.append({"constraint_id": cid, "type": "member_min_gap_override", "song_id": s1,
                                     "message": f"成員「{m}」在 {label(s1)} 與 {label(s2)} 之間只隔 {gap} 首（希望 {need_s} 首以上）"})

        # 其他約束
        for c in constraints:
            sid, t, p = c.get("song_id"), c.get("type"), c.get("params", {})
            if sid not in where or t == "member_min_gap_override":
                continue
            day, pos, tmin, timing = where[sid]
            hhmm = min_to_hhmm(int(round(tmin)))
            msg = None
            if t == "time_after" and tmin < hhmm_to_min(p["time"]):
                msg = f"{label(sid)} {c.get('song_name', '')} 預計 {hhmm} 開始，早於要求的 {p['time']}"
            elif t == "time_before" and tmin > hhmm_to_min(p["time"]):
                msg = f"{label(sid)} {c.get('song_name', '')} 預計 {hhmm} 開始，晚於要求的 {p['time']}"
            elif t == "time_window" and not (hhmm_to_min(p["start_time"]) <= tmin <= hhmm_to_min(p["end_time"])):
                msg = f"{label(sid)} {c.get('song_name', '')} 預計 {hhmm} 開始，不在 {p['start_time']}~{p['end_time']} 之間"
            elif t == "section_preference":
                lo, hi = timing.section_range(p["section"])
                if not lo <= pos <= hi:
                    msg = f"{label(sid)} 不符合場次偏好 {p['section']}（第 {day} 天第 {pos} 首，應在第 {lo}~{hi} 首）"
            elif t == "position_bound":
                op, k = p["operator"], int(p["index"])
                if not ((op == "<=" and pos <= k) or (op == ">=" and pos >= k) or (op == "==" and pos == k)):
                    msg = f"{label(sid)} 不符合位置限制 {op} 第 {k} 首（目前第 {pos} 首）"
            elif t == "relative_order":
                bad = []
                for ref in p.get("reference_song_ids", []):
                    if ref not in where:
                        continue
                    rd, rp = where[ref][0], where[ref][1]
                    a, b = (day, pos), (rd, rp)
                    if (p["relation"] == "before" and a >= b) or (p["relation"] == "after" and a <= b):
                        bad.append(label(ref))
                if bad:
                    word = "之前" if p["relation"] == "before" else "之後"
                    msg = f"{label(sid)} 應排在 {'、'.join(bad)} {word}"
            elif t == "song_distance":
                ref = p.get("reference_song_id")
                if ref in where and where[ref][0] == day:
                    gap = abs(pos - where[ref][1]) - 1
                    if gap < int(p["min_gap"]):
                        msg = f"{label(sid)} 與 {label(ref)} 只隔 {gap} 首（至少要 {p['min_gap']} 首）"
            elif t == "day_assignment" and day != int(p["day"]):
                msg = f"{label(sid)} 應在第 {p['day']} 天，目前排在第 {day} 天"
            if msg:
                rec = {"constraint_id": c.get("constraint_id"), "type": t, "song_id": sid, "message": msg}
                (hard if c.get("priority") == "hard" else soft).append(rec)

        return {"valid": not hard, "hard_violations": hard, "soft_violations": soft,
                "member_gap_report": gap_report}

    # ---------- 3. 最少變動微調 ----------
    def adjust_schedule(self, catalog: list[dict], current_schedule: list[dict], constraints: list[dict],
                        config: dict) -> dict[str, Any]:
        catalog_map = {s["song_id"]: s for s in catalog}
        rng = random.Random(int(config.get("random_seed", 42)))
        iters = int(config.get("adjust_iterations", 30000))
        old_orders = self._day_orders_from_schedule(current_schedule, catalog_map)
        old_seq = [sid for d in sorted(old_orders) for sid in old_orders[d]]
        old_index = {it["song_id"]: int(it["index"]) for it in current_schedule if it.get("song_id") in catalog_map}
        # 保持原本順序；目錄裡新出現的歌放最後
        seq = old_seq + [s["song_id"] for s in catalog if s["song_id"] not in old_seq]
        orig_pos = {sid: i + 1 for i, sid in enumerate(old_seq)}
        model = _Model(seq, catalog_map, constraints, config, orig_pos=orig_pos)
        # 第一步：從原舞序做「貪婪交換」，每次只換最划算的一組 → 動最少的歌
        best_order = _greedy_swaps(model, list(range(model.n)))
        best_cost = model.total(_positions(best_order, model.n))
        # 若還有硬性違規（卡在局部最佳），再用低溫模擬退火找，最後仍取成本最低者
        if best_cost >= HARD_W:
            for _ in range(int(config.get("adjust_restarts", 3))):
                order = _anneal(model, best_order, iters, rng, t0=30.0, t1=0.2, insert_prob=0.03)
                order = _greedy_swaps(model, order)
                cost = model.total(_positions(order, model.n))
                if cost < best_cost - 1e-9:
                    best_order, best_cost = order, cost
        new_schedule = self._annotate([seq[s] for s in best_order], catalog_map, config)
        diff = []
        for item in new_schedule:
            o = old_index.get(item["song_id"])
            if o != item["index"]:
                diff.append({"song_id": item["song_id"], "song_name": item["song_name"],
                             "old_index": o, "new_index": item["index"]})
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
    import time
    from config import DATA_DIR, DEFAULT_SCHEDULE_CONFIG

    with open(DATA_DIR / "songs.json", encoding="utf-8") as f:
        songs = json.load(f)
    with open(DATA_DIR / "parsed_constraints.json", encoding="utf-8") as f:
        cons = json.load(f)["constraints"]
    cfg = dict(DEFAULT_SCHEDULE_CONFIG)
    t = time.time()
    res = RealSolver().generate_schedule(songs, cons, cfg)
    print(f"status={res['status']}  硬性衝突={len(res['conflicts'])}  軟性未滿足={len(res['soft_violations'])}  "
          f"耗時 {time.time() - t:.1f}s  換場 {cfg.get('transition_minutes', 0)} 分")
    for it in res["schedule"]:
        print(f"{it['index']:>2}. {it['estimated_time']}  {it['song_id']}  {it['song_name']}")
    for v in res["conflicts"] + res["soft_violations"]:
        print("  -", v["message"])
