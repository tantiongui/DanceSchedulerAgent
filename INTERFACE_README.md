# 韓舞社舞序排程系統 — 專案架構與串接說明

> **UI 整合入口（郭又銨）**：請先開啟 `啟動排歌UI.ipynb`，或執行 `python app.py --share`。實際介面使用 Gradio、課程模型與 `RealSolver`，支援跨裝置分享、共用儲存、單曲備註編輯、AI 對話微調與 Excel 匯出。完整操作請見 [UI_README.md](UI_README.md)。以下為原始模組介面規格，時間等預設值請以目前 `config.py` 為準。

## 一、專案簡介與整體架構

本系統結合大型語言模型（LLM）與排程演算法，處理大型表演（約 50 首曲目）的舞序排程與後續微調。系統拆分為三個模組：

- **A 部分（Agent 核心與口語解析）**：將口語備註轉譯為結構化約束、根據對話意圖呼叫工具，並將演算法結果整理為自然語言回覆。
- **B 部分（排程與微調演算法）**：依據結構化約束進行初版排程、衝突檢查，以及最少曲目變動的微調。
- **C 部分（前端與資料串接）**：串接 Google Sheets / Excel 匯入名單與備註、呈現舞序與調整前後差異，並提供對話微調視窗。

### 運作流程設計（混合架構）
1. **初版排程（固定流程）**：匯入名單與備註後，直接呼叫 `agent.run_initial_pipeline()`，依序執行批次約束解析、初次排程與結果摘要，不經由 LLM 猜測意圖，確保穩定與效率。
2. **後續微調（Agent 對話路由）**：在對話視窗呼叫 `agent.chat()`，由 LLM 依對話上下文判斷意圖（微調舞序、檢查衝突、重新排程、解釋原因或反問模糊需求），自動解析新條件並呼叫對應的演算法工具。

---

## 二、專案目錄結構

```text
dance_scheduler_agent/
├── INTERFACE_README.md        # 本說明文件
├── config.py                  # LLM API 設定、模型名稱、預設排程參數（開演時間、間隔等）
├── schemas.py                 # Pydantic 資料結構與強型別驗證（Song, Constraint, AgentResponse）
├── data_loader.py             # 讀取原始 Excel，清洗空白與人名括號，輸出標準 JSON
├── llm_client.py              # 封裝 OpenAI SDK 呼叫課程 vLLM，處理 Qwen3 思考標籤與 JSON 抽取
├── constraint_parser.py       # 口語備註轉譯器（內含驗證失敗自動修復迴圈）
├── parse_all_remarks.py       # 批次解析全部備註並輸出 data/parsed_constraints.json
├── solver_interface.py        # B 部分須實作的 BaseSolver 抽象介面，與開發用 MockSolver
├── agent.py                   # DanceSchedulerAgent 主類別（含初版流程與對話微調入口）
├── prompts/
│   ├── parser_prompt.py       # 約束解析系統提示詞（含完整歌單索引與時間換算規則）
│   └── agent_prompt.py        # 意圖路由與結果回覆系統提示詞
├── data/
│   ├── 成發舞序.xlsx           # 原始社團曲目、成員名單與調查備註
│   ├── songs.json             # 清洗後的 54 首標準化歌單（S01 ~ S54）
│   ├── raw_remarks.json       # 對應之 47 條原始口語備註
│   └── parsed_constraints.json# 已解析完成之 47 條結構化約束
└── tests/
    └── test_agent_suite.py    # 自動化測試（口語解析、未知歌名澄清與端到端對話流程）
```

---

## 三、開發環境與 LLM 設定

本組於課程 Server（`group01`）共用同一個 Conda 環境，請勿重複建立環境或另行佔用 GPU 部署模型：

```bash
conda activate dance_agent
cd ~/dance_scheduler_agent
```

- **Python 版本**：3.11
- **主要套件**：`openai`、`pydantic`、`openpyxl`、`pytest`、`python-dotenv`
- **LLM 服務**：直接透過課程伺服器預設環境變數（`LLM_BASE_URL=http://127.0.0.1:8000/v1`）呼叫已架設的 vLLM 服務。
- **預設模型**：`qwen3-14b`（Context 上限 16,384 tokens，`temperature=0`，`llm_client.py` 預設關閉思考模式以加快 JSON 輸出）。

### 常用測試指令
```bash
# 重新讀取 Excel 並產出 songs.json / raw_remarks.json
python data_loader.py

# 批次解析全部 47 條備註並更新 parsed_constraints.json
python parse_all_remarks.py

# 執行 Agent 簡易情境測試
python agent.py

# 執行完整自動化測試（8 項測試）
python -m pytest -v tests/test_agent_suite.py
```

---

## 四、排程演算法模組（B 部分）介面規格

請繼承 `solver_interface.py` 中的 `BaseSolver`，實作以下三個方法（回傳格式可參考同檔案內的 `MockSolver`）。

### 1. 輸入資料格式

- `catalog: list[dict]`（結構同 `data/songs.json`）：
  ```json
  {"song_id": "S03", "song_name": "RIIZE - FAME", "members": ["M001", "..."], "leader": "M002", "duration_sec": 240, "day": 1}
  ```
- `config: dict`（預設值見 `config.py`）：
  ```json
  {"start_time": "18:30", "avg_song_minutes": 4.0, "default_min_gap": 4, "intermission_after_index": 25, "days": 1}
  ```
- `constraints: list[dict]`（結構同 `data/parsed_constraints.json` 內的 `constraints` 欄位）：
  每筆約束包含 `constraint_id`、`song_id`、`song_name`、`type`、`priority`（`"hard"` 或 `"soft"`）、`params`、`raw_remark`。
  支援的 9 種 `type` 與對應 `params`：
  1. `time_after`：`{"time": "19:30"}`（24 小時制 `HH:MM`）
  2. `time_before`：`{"time": "21:00"}`
  3. `time_window`：`{"start_time": "20:00", "end_time": "21:00"}`
  4. `relative_order`：`{"relation": "before" | "after", "reference_song_ids": ["S52", "S07"]}`
  5. `section_preference`：`{"section": "first_half" | "first_half_late" | "first_half_last" | "second_half" | "second_half_early" | "before_intermission"}`
  6. `position_bound`：`{"operator": "<=" | ">=" | "==", "index": 5}`
  7. `song_distance`：`{"reference_song_id": "S10", "min_gap": 6}`
  8. `member_min_gap_override`：`{"min_gap": 6}`（覆寫該曲目成員的預設間隔）
  9. `day_assignment`：`{"day": 1 | 2}`

### 2. 方法與回傳格式

- `generate_schedule(catalog, constraints, config) -> dict`
  ```json
  {
    "status": "ok | infeasible",
    "schedule": [{"index": 1, "song_id": "S01", "song_name": "...", "day": 1, "estimated_time": "18:30", "section": "first_half"}],
    "soft_violations": [{"constraint_id": "C001", "type": "...", "song_id": "S32", "message": "..."}],
    "conflicts": [{"type": "member_gap", "message": "...", "song_ids": ["S01", "S05"]}]
  }
  ```
- `validate_schedule(catalog, schedule, constraints, config) -> dict`
  ```json
  {"valid": true, "hard_violations": [...], "soft_violations": [...], "member_gap_report": [...]}
  ```
- `adjust_schedule(catalog, current_schedule, constraints, config) -> dict`
  ```json
  {
    "status": "ok | infeasible",
    "new_schedule": [...],
    "moved_count": 2,
    "diff": [{"song_id": "S20", "song_name": "BTS - DNA", "old_index": 20, "new_index": 5}],
    "soft_violations": [...],
    "conflicts": [...]
  }
  ```

整合時，將演算法類別（例如 `RealSolver`）傳入 `DanceSchedulerAgent(catalog=songs, solver=RealSolver())` 即可替換 `MockSolver`。

---

## 五、前端介面模組（C 部分）串接規格

前端只需初始化 `DanceSchedulerAgent`，並依操作情境呼叫以下兩個方法：

### 1. 初版排程（批次匯入名單與備註）
```python
from agent import DanceSchedulerAgent
from solver_interface import MockSolver  # 整合階段替換為 B 部分的排程器

agent = DanceSchedulerAgent(catalog=songs, solver=MockSolver())
init_res = agent.run_initial_pipeline(remarks_list)
# 回傳欄位：status, reply_text, parsed_constraints, parse_warnings, schedule, conflicts, soft_violations
```

### 2. 後續對話微調
```python
res = agent.chat("幫我把 BTS - DNA 改到 20:30 之後，其他盡量不要動")
# 回傳欄位：
# - reply_text (str)：顯示於對話框的文字回覆
# - action_taken (str)：執行的動作類型（adjust_schedule / generate_schedule / validate_schedule / ask_clarification / explain_only）
# - new_constraints (list)：本回合新增解析的約束
# - schedule (list | None)：更新後的舞序清單
# - diff (list | None)：曲目位置變動明細
# - moved_count (int | None)：變動曲目數
# - needs_clarification (bool)：是否需要使用者補充資訊
```
