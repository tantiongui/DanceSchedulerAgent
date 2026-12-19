# StageFlow：AI 舞序工作台

整合負責：郭又銨。使用現有 `DanceSchedulerAgent`、課程 qwen3-14b 和 `RealSolver`，不使用 Google AppSheet，也不另行部署模型或占用 GPU。

## 在課程 JupyterLab 啟動

1. 將整個 `dance_scheduler_agent` 資料夾放到課程伺服器，保留 `data/`、`prompts/` 等子目錄。
2. 開啟 `啟動排歌UI.ipynb`，選擇現有 `dance_agent` 環境的 Python 3.11 kernel。
3. 依序執行 Notebook。安裝套件使用 `%pip`，會安裝到目前 kernel；若原本載入過其他版本 Gradio，安裝後先重啟 kernel。
4. 執行啟動格，將輸出的 `https://…gradio.live` 網址開在手機、平板或其他電腦。

此網址是展示用的暫時分享網址。課程程式與 kernel 必須持續運作；重啟可能更換網址。分享通道需要課程伺服器允許對外連線；若顯示 `Could not create share link`，請確認網路是否允許 Gradio 的分享服務。這個專案的本機執行不等於課程網址已成功建立。

若使用交付的 `StageFlow_JupyterLab.zip`，可上傳到 JupyterLab，並在 Terminal 解壓縮到獨立資料夾，避免覆寫組員現有檔案：

```bash
python -m zipfile -e StageFlow_JupyterLab.zip .
```

接著開啟 `StageFlow_JupyterLab/啟動排歌UI.ipynb`。首次解壓縮後，請持續使用同一個資料夾，才能保留 `data/workspace.json` 的操作結果。

也可在 JupyterLab Terminal 執行：

```bash
conda activate dance_agent
cd ~/dance_scheduler_agent
python -m pip install -r requirements-ui.txt
python check_environment.py
python app.py --share
```

僅在執行主機預覽：`python app.py`。Notebook 的 `launch_app()` 預設開啟分享；命令列必須加 `--share`。

## 使用流程

1. 按「產生初版舞序」。初次沿用專案已解析的備註快取，直接呼叫正式排程器，不必把所有備註重新送給模型。
2. 點選舞序表任一列，或從歌曲選單搜尋，直接修改下方「排歌需求／補充說明」，按儲存。
3. 儲存後標示「待套用」。按「依目前條件微調」「檢查衝突」或傳送 AI 訊息時，只重新解析修改過的備註。解析失敗或需要澄清會中止該次操作，保留已存備註與原舞序，不會把舊規則悄悄當成新規則。
4. 在 AI 助理輸入例如「把 BTS - DNA 排到 20:30 之後，其他盡量不要動」。使用現有 Agent 判斷意圖、解析條件、執行工具與說明結果。
5. 在「衝突與提醒」「調整前後差異」「目前排歌條件」查看結果。必要時調整演出參數後重新排歌。
6. 按「匯出 Excel」，再點下方下載檔案。內含舞序、原始說明、必要與偏好條件、檢查結果及本次異動；草稿會標明狀態。

備註條件與 AI 對話條件分開保存，但共同參與排歌。修改單曲說明只替換該曲的備註條件。若對話新增的條件不再適用，可在「演出設定」勾選確認後清除對話條件與紀錄。

平均歌長與換場時間用於估算時程，現有排程器不使用各曲不同的 `duration_sec`。多天表演平均分配曲目，每天使用相同開演時間。微調以既有演算法的變動成本盡量減少異動，不保證全域最少；搜尋未成功也不代表已證明無解。

## 多裝置與儲存

- 所有裝置共用同一個服務實例與對話，畫面每 5 秒同步。同步不會覆蓋尚未儲存的備註或設定輸入。
- 多裝置編輯同一首歌時，系統會攔截過期存檔；按「重新載入這首歌」取得最新內容後再修改。
- 同一個服務內的排歌與存檔依序執行，較長的模型推論或求解期間，其他操作會等待。
- 所有操作的狀態以原子替換寫入 `data/workspace.json`，重啟後會恢復。原始 `songs.json`、`raw_remarks.json`、`parsed_constraints.json` 和 Excel 不會被 UI 改寫。
- 每份資料僅啟動一個 UI 程式。重複執行 Notebook 啟動格會先關閉該 Notebook 上次建立的 UI；不要同時在另一個 Terminal 啟動同一份專案。
- 如需回到原始資料，先關閉 UI、備份 `data/workspace.json`，再將其改名。下次啟動會重新載入原始資料。
- 匯出檔位於 `data/exports/`，每次產生獨立檔案，避免多人下載時互相覆寫。

## 模型與登入設定

沿用課程環境變數；**必須在匯入 `app` 前設定**，改動後請重啟 kernel：

```python
import os
os.environ["LLM_BASE_URL"] = "http://127.0.0.1:8000/v1"
os.environ["LLM_MODEL"] = "qwen3-14b"
# 若課程有指定金鑰，再設定 LLM_API_KEY，勿把金鑰寫進分享的 Notebook。
```

Notebook 提供 `getpass` 登入設定，分享網址可加帳密。所有登入使用者仍共用同一份專案。命令列可使用 `UI_USERNAME` 與 `UI_PASSWORD`，兩者須同時設定。API 金鑰只在 Python 後端使用，不會顯示於介面。

## 整合檔案

| 檔案 | 用途 |
| --- | --- |
| `app.py` | Gradio 6 介面、事件串接、網址分享 |
| `ui_service.py` | 共用資料、原子儲存、備註替換、正式排程器、Excel 匯出 |
| `check_environment.py` | 套件與課程模型的唯讀連線檢查 |
| `啟動排歌UI.ipynb` | JupyterLab 啟動入口 |
| `requirements-ui.txt` | UI 與既有 Agent 的套件依賴 |
| `tests/test_ui_service.py` | 不連模型的整合測試 |

測試：`python -m pytest -q tests/test_ui_service.py`。既有 `test_agent_suite.py` 需要課程模型，應在課程伺服器另行驗證。

Gradio 6 的 theme/css 在 `launch()` 設定，請勿改成 Gradio 5 的 `Blocks(css=...)` 寫法。

本機驗證：Python 3.11.9、Gradio 6.33.0；UI 整合與排程器回歸測試共 32 項通過，並在 Chrome 實測排歌、搜尋、點選編輯、儲存、檢查與 Excel 匯出。課程模型推論與對外分享需在課程環境實測。

參考官方文件：[分享網址](https://www.gradio.app/guides/sharing-your-app)、[Gradio 6 遷移說明](https://www.gradio.app/guides/gradio-6-migration-guide)。
