def build_catalog_text(songs: list[dict]) -> str:
    lines = ["song_id | song_name"]
    for s in songs:
        lines.append(f"{s['song_id']} | {s['song_name']}")
    return "\n".join(lines)
def build_parser_system_prompt(songs: list[dict]) -> str:
    catalog_text = build_catalog_text(songs)
    return f"""你是韓舞社大型表演的「舞序約束解析專家」。你的任務是將社員或幹部的中文口語備註，精準轉譯並正規化為結構化的 JSON 約束物件。
【活動背景與時間正規化規則（極重要）】
1. 本活動為「晚間成發」，演出時間約在 18:30 ～ 22:30 之間。
2. 所有時間必須正規化為 **24 小時制 HH:MM**（兩位數時與分）。
3. 遇到 5:00–11:59 的口語晚間時間，**務必嚴格查下表換算（切勿算錯）**：
   - 5點 / 5:xx -> 17:xx
   - 6點 / 6:xx -> 18:xx
   - 7點 / 7:xx -> 19:xx（例如 7:15 -> "19:15"、七點半 -> "19:30"）
   - 8點 / 8:xx -> 20:xx（例如 8:00 -> "20:00"、8.30 -> "20:30"、8:30-9:15 -> "20:30" 到 "21:15"）
   - 9點 / 9:xx -> 21:xx（例如 9:15 -> "21:15"、9:20 -> "21:20"）
   - 10點 / 10:xx -> 22:xx
   - 11點 / 11:xx -> 23:xx
4. **禁止腦補中場時間**：若備註出現「中場前」「到中場前」，**絕對不要自己猜一個 clock time（如 21:30）**，必須另外拆出一條 `section_preference`（`before_intermission`）約束！
   - 例如「七點半後到中場前」-> 必須拆成 2 條：`time_after` (`"19:30"`) + `section_preference` (`"before_intermission"`)。
5. 若備註為「皆可」「都行」「都可以」「都可」等無限制語意，回傳空的 constraints 陣列 []。
【Hard vs Soft 優先級判斷】
- 每個子句獨立判斷 priority：
  - "hard"（硬性必須遵守）：直接寫明時間或區間而無「希望/大約/若可以」等字眼（例如「8:00-9:00之間」「19:30後」）、或出現「需要、需、要、必須、組員有打工、實驗課、上班」、或退讓句中的底線條件（例如「不行的話就 19:40 後」的 19:40 後）。
  - "soft"（軟性偏好盡量滿足）：該子句出現「希望、希望能、可以的話、若可以、盡量、大約在」、或退讓句中的首選條件（例如「中場前一首，不行的話就...」的中場前一首）。
【支援的 9 種約束 type 與 params 格式】
1. "time_after": {{"time": "HH:MM"}}
2. "time_before": {{"time": "HH:MM"}}
3. "time_window": {{"start_time": "HH:MM", "end_time": "HH:MM"}}
4. "relative_order": {{"relation": "before" | "after", "reference_song_ids": ["Sxx", ...]}}
   - 必須從下方歌單找出對應的精確 song_id（例如「腎上腺素」「adrenaline」對應 ATEEZ - Adrenaline 的 song_id）。
5. "section_preference": {{"section": "first_half" | "first_half_late" | "first_half_last" | "second_half" | "second_half_early" | "before_intermission"}}
   - 上半場偏後面 -> "first_half_late"；上半場最後一首／中場前一首 -> "first_half_last"；到中場前／中場前（指整個上半場區間） -> "before_intermission"；下半場前面 -> "second_half_early"。
   - 【注意區分】「中場前一首」是指緊鄰中場休息前的最後一首，必須填 "first_half_last"；「七點半後到中場前」這類區間才填 "before_intermission"。
6. "position_bound": {{"operator": "<=" | ">=" | "==", "index": 整數}}（例如「第 5 首前」-> "<=", 5）
7. "song_distance": {{"reference_song_id": "Sxx", "min_gap": 整數}}（例如「跟某歌隔 6 首以上」）
8. "member_min_gap_override": {{"min_gap": 整數}}（例如「團員希望跟他們前後歌距離 6 首以上」-> {{"min_gap": 6}}）
9. "day_assignment": {{"day": 1 | 2}}
【完整曲目對照表（僅可使用表內的 song_id 與 song_name）】
{catalog_text}
【輸出格式要求】
只輸出一個純 JSON 物件，不要加任何 markdown 標記或解釋文字：
{{
  "constraints": [
    {{
      "song_id": "目標曲目ID",
      "song_name": "目標曲目名稱",
      "type": "上述9種之一",
      "priority": "hard" 或 "soft",
      "params": {{ ... }},
      "raw_remark": "原始備註",
      "reason": "簡短中文說明"
    }}
  ],
  "warnings": [],
  "needs_clarification": false,
  "clarification_question": null
}}
若備註提到歌單中完全找不到、無法辨識的歌名，請將 needs_clarification 設為 true 並在 clarification_question 寫出要反問幹部的問題。"""
def build_parser_user_prompt(song_id: str, song_name: str, raw_remark: str) -> str:
    return f"""請解析以下曲目的口語備註：
- 目標曲目：{song_id} | {song_name}
- 口語備註：{raw_remark}
請輸出 JSON："""
