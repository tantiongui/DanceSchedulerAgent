# StageFlow：基於代理型人工智慧之大型表演舞序排程與調整系統

本專案為清華大學 Agentic AI 課程第 1 組期末專題，結合大型語言模型（`qwen3-14b`）的自然語言理解能力與確定性排程演算法（模擬退火＋貪婪兩兩交換），解決大型社團公演（54 首曲目、47 條口語備註、跨組換裝間隔）的舞序排程與最少變動微調問題。

## 系統架構

系統分為三個協作模組：

- **Agent 核心與口語解析（`agent.py`、`constraint_parser.py`、`schemas.py`）**
  - 使用 Pydantic 定義 9 種結構化約束型別（時間、相對順序、半場區段、位置限制、曲目/成員間隔、分天演出），區分 `hard` / `soft` 優先級。
  - 內建 Generate → Validate → Repair 自動修復迴圈與目錄對齊檢查。
  - 採用混合架構：初版排程走固定管線 `run_initial_pipeline()`，後續微調由對話視窗 `chat()` 動態判斷意圖並呼叫工具。
- **排程與微調演算法（`real_solver.py`、`solver_interface.py`）**
  - 純 Python 標準函式庫實作，零額外求解器依賴。
  - 初版排程採模擬退火（Simulated Annealing）搜尋可行解；微調階段以移動懲罰權重、舊軟性偏好降權與貪婪兩兩交換降低異動曲目數。
- **互動式操作介面（`app.py`、`ui_service.py`、`start.ipynb`）**
  - 基於 Gradio 6，支援瀏覽舞序、單曲備註編輯、AI 對話微調、衝突與異動明細檢視及匯出 Excel。

## 目錄結構

```text
StageFlow/
├── app.py                           # Gradio 6 網頁介面與啟動入口
├── ui_service.py                    # 狀態管理、原子儲存、排程與 Excel 匯出
├── start.ipynb                      # JupyterLab 啟動 Notebook
├── check_environment.py             # 套件與模型 API 連線檢查
├── config.py                        # LLM API 位址、模型與預設排程參數
├── schemas.py                       # Pydantic 資料合約與 9 種約束驗證
├── llm_client.py                    # OpenAI 相容 API 封裝與 JSON 抽取
├── data_loader.py                   # 原始 Excel 讀取與資料清洗
├── constraint_parser.py             # 口語備註轉譯器（含自動修復迴圈）
├── parse_all_remarks.py             # 批次解析備註並產出 parsed_constraints.json
├── solver_interface.py              # BaseSolver 抽象介面與 MockSolver
├── real_solver.py                   # RealSolver（模擬退火＋最少變動微調）
├── agent.py                         # DanceSchedulerAgent 主類別
├── prompts/
│   ├── parser_prompt.py             # 約束解析提示詞
│   └── agent_prompt.py              # 意圖路由與結果說明提示詞
├── data/
│   ├── 成發舞序.xlsx                 # 社團曲目、名單與備註（成員姓名已去識別化為 M001–M157）
│   ├── songs.json                   # 清洗後 54 首曲目（成員姓名已去識別化）
│   ├── raw_remarks.json             # 47 條原始備註
│   └── parsed_constraints.json      # 已解析之結構化約束快取
├── tests/
│   ├── test_agent_suite.py          # Agent 與口語解析測試（需連 LLM API）
│   ├── test_real_solver.py          # 排程演算法測試
│   └── test_ui_service.py           # UI 服務層整合測試（無需連 LLM）
├── requirements-ui.txt              # Python 套件清單
├── INTERFACE_README.md              # 模組串接介面規格
├── UI_README.md                     # UI 啟動與操作說明
└── Agentic_AI_Final_Report_Group1.md# 期末專題報告
```

## 快速開始

### 1. 安裝套件

```bash
python -m pip install -r requirements-ui.txt
```

### 2. 設定模型環境變數（預設連線本機 vLLM）

```bash
export LLM_BASE_URL="http://127.0.0.1:8000/v1"
export LLM_MODEL="qwen3-14b"
# 若需自訂金鑰，再設定 LLM_API_KEY（請勿將真實金鑰寫入程式碼）
```

### 3. 檢查環境並啟動介面

```bash
python check_environment.py
python app.py
# 若在課程 JupyterLab 上需要暫時分享網址：
python app.py --share
```

### 4. 執行測試

```bash
# 不需連線 LLM 的單元與整合測試
python -m pytest -q tests/test_real_solver.py tests/test_ui_service.py

# 需連線 LLM API 的口語解析與端到端測試
python -m pytest -v tests/test_agent_suite.py
```

## 補充文件

- 介面合約與資料格式：[INTERFACE_README.md](INTERFACE_README.md)
- Gradio UI 使用與多裝置同步說明：[UI_README.md](UI_README.md)
- 完整期末專題報告：[Agentic_AI_Final_Report_Group1.md](Agentic_AI_Final_Report_Group1.md)
