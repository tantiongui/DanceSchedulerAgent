"""StageFlow: a shared dance scheduling workbench for the course JupyterLab."""
import argparse
import html
import json
import os
from pathlib import Path

import gradio as gr

from ui_service import SchedulerService, UserInputError

CSS = """
.gradio-container {max-width:1560px!important;margin:auto!important;font-family:Inter,'Noto Sans TC','Microsoft JhengHei',sans-serif!important;}
body {background:#f3f6fb;}
#brand {background:linear-gradient(115deg,#10263e,#253b61);padding:28px 32px;border-radius:20px;color:#fff;margin:12px 0 6px;}
#brand .eyebrow {color:#71dcca;font-size:14px;font-weight:650;letter-spacing:.16em;margin-bottom:8px;}
#brand h1 {font-size:32px;line-height:1.3;margin:0 0 8px;font-weight:750;color:white;}
#brand p {color:#d3dceb;font-size:16px;margin:0;line-height:1.7;}
.stats {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:8px 0;}
.stat {background:white;border:1px solid #e0e7f0;border-radius:15px;padding:18px 22px;}
.stat .label {font-size:14px;color:#60728b;}.stat .number {font-size:28px;color:#17314f;font-weight:750;line-height:1.5;}
.stat .detail {font-size:14px;color:#72839a;}.stat.warn .number {color:#b45a1e;}.stat.ok .number {color:#087f71;}
#workspace-status {border-left:4px solid #13a58e;background:#edf9f6;padding:12px 18px;border-radius:8px;font-size:14px;}
#workspace-status p {margin:0;white-space:pre-wrap;}
#schedule-panel,#agent-panel {background:white;border:1px solid #e0e7f0;border-radius:17px;padding:18px;}
#agent-panel {background:#f8faff;}
.gradio-container button {font-weight:650!important;min-height:42px;}
.gradio-container textarea,.gradio-container input {font-size:16px!important;}
.gradio-container label,.gradio-container table {font-size:14px!important;}
#song-detail {background:#f4f7fb;border-radius:10px;padding:10px 14px;min-height:44px;}
.hint {font-size:14px;color:#65758b;line-height:1.7;}
#footer-note {font-size:14px;color:#6d7c90;text-align:center;padding:12px;}
@media(max-width:760px){.stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.stat{padding:12px}.stat .number{font-size:23px}#brand{padding:22px 18px}#brand h1{font-size:26px}#schedule-panel,#agent-panel{padding:12px}}
"""


def make_theme():
    return gr.themes.Soft(primary_hue="teal", secondary_hue="slate", neutral_hue="slate",
                          font=["Microsoft JhengHei", "Arial", "sans-serif"]).set(
        body_background_fill="#f3f6fb", block_background_fill="#ffffff",
        block_border_width="1px", block_radius="12px", button_primary_background_fill="#087f71",
        button_primary_background_fill_hover="#066a5f", button_primary_text_color="#ffffff",
    )


def build_app(service=None):
    service = service or SchedulerService()
    initial = service.snapshot()
    choices = [(f"{s['song_id']} · {s['song_name']}", s["song_id"]) for s in initial["catalog"]]
    first_id = initial["catalog"][0]["song_id"]

    def song_editor(sid):
        state = service.snapshot()
        song = next((s for s in state["catalog"] if s["song_id"] == sid), None)
        if not song:
            raise gr.Error("請先選擇一首歌曲。")
        text = state["remarks"][sid]
        detail = (f"**{html.escape(song['song_name'])}**　｜　負責人：{html.escape(song.get('leader') or '未填寫')}\n\n"
                  f"成員（{len(song['members'])} 人）：{html.escape('、'.join(song['members']))}")
        return text, text, detail

    def table_rows(state, search, day):
        catalog = {s["song_id"]: s for s in state["catalog"]}
        rows = state["schedule"] or [{"song_id": s["song_id"], "song_name": s["song_name"]} for s in state["catalog"]]
        dirty = set(service.pending(state))
        query = str(search or "").strip().casefold()
        output = []
        for item in rows:
            song = catalog[item["song_id"]]
            sid = song["song_id"]
            text = state["remarks"][sid]
            if query and query not in " ".join([sid, song["song_name"], song.get("leader") or "", *song["members"], text]).casefold():
                continue
            if day != "全部" and item.get("day") != int(day[-1]):
                continue
            output.append([item.get("day", "—"), item.get("index", "—"), service.display_time(item),
                           sid, song["song_name"], "、".join(song["members"]), text,
                           "待套用" if sid in dirty else "已套用"])
        return output

    def render(search="", day="全部"):
        state = service.snapshot()
        validation = state.get("validation")
        pending = service.pending(state)
        hard = len(validation.get("hard_violations", [])) if validation else None
        soft = len(validation.get("soft_violations", [])) if validation else None
        status = ("尚未排歌" if not state["schedule"] else "設定待重排" if service.config_pending(state)
                  else "備註待套用" if pending else "檢查通過" if hard == 0 else "待解決草稿")
        cards = [("演出曲目", str(len(state["catalog"])), "來自專案真實歌單", ""),
                 ("舞序狀態", status, f"{len(pending)} 首備註待套用" if pending else "依目前條件驗證", "ok" if status == "檢查通過" else ""),
                 ("硬性衝突", "—" if hard is None else str(hard), "成員間隔、時間與順序", "warn" if hard else ""),
                 ("本次異動", str(len(state["diff"])), f"偏好未滿足：{soft if soft is not None else '—'} 項", "")]
        stats = '<div class="stats">' + "".join(
            f'<div class="stat {color}"><div class="label">{label}</div><div class="number">{html.escape(number)}</div><div class="detail">{detail}</div></div>'
            for label, number, detail, color in cards) + "</div>"
        saved = f"共用版本 v{state['revision']} · " + (f"上次儲存 {state['updated_at']}" if state["updated_at"] else "尚未修改")
        notice = f"**{saved}**\n\n{state['last_message']}"
        issues = []
        if service.config_pending(state):
            issues.append(["設定待重排", "全部", "表列時間與分天安排屬於上次排程，請重新產生舞序。"])
        for sid in pending:
            issues.append(["待套用", sid, "該曲備註已儲存，下一次排歌或檢查時解析。"])
        for key, label in (("hard_violations", "硬性衝突"), ("soft_violations", "偏好未滿足")):
            for row in (validation or {}).get(key, []):
                issues.append([label, row.get("song_id") or "、".join(row.get("song_ids", [])), row.get("message", str(row))])
        for row in state.get("last_attempt_conflicts", []):
            issues.append(["上次搜尋", row.get("song_id") or "、".join(row.get("song_ids", [])), row.get("message", str(row))])
        diff = [[r["song_id"], r["song_name"], r.get("old_day", 1), r["old_index"], r.get("new_day", 1), r["new_index"]] for r in state["diff"]]
        rules = []
        for source, rows in (("單曲備註", state["base_constraints"]), ("AI 對話", state["chat_constraints"])):
            rules.extend([[source, c["song_id"], "必要" if c["priority"] == "hard" else "偏好", c["type"], json.dumps(c["params"], ensure_ascii=False)] for c in rows])
        return stats, notice, table_rows(state, search, day), issues, diff, rules, state["messages"]

    with gr.Blocks(title="StageFlow｜AI 舞序工作台", analytics_enabled=False) as demo:
        gr.HTML('<div id="brand"><div class="eyebrow">STAGEFLOW / 第一組期末專題</div><h1>把舞台，交給好順序。</h1><p>編輯每首歌的需求，和 AI 一起排出適合大家的舞序。</p></div>')
        stats = gr.HTML()
        with gr.Row():
            generate = gr.Button("產生初版舞序", variant="primary", scale=2)
            adjust = gr.Button("依目前條件微調", scale=2)
            validate = gr.Button("檢查衝突", scale=1)
            export = gr.Button("匯出 Excel", scale=1)
        notice = gr.Markdown(elem_id="workspace-status")
        with gr.Row(equal_height=False):
            with gr.Column(scale=7, min_width=340, elem_id="schedule-panel"):
                gr.Markdown("### 舞序總覽")
                with gr.Row():
                    search = gr.Textbox(label="搜尋歌曲或成員", placeholder="歌名、編號、成員或備註", scale=3)
                    day = gr.Dropdown(["全部", "第 1", "第 2"], value="全部", label="演出天數", scale=1)
                table = gr.Dataframe(headers=["天", "順序", "預計時間", "編號", "歌曲", "成員", "補充說明", "備註狀態"],
                                     datatype=["str"] * 8, type="array", interactive=False, max_height=390,
                                     wrap=True, label="點選任一列，可在下方編輯該曲備註")
                gr.Markdown("### 單曲補充說明")
                song = gr.Dropdown(choices, value=first_id, label="選擇歌曲", filterable=True)
                detail = gr.Markdown(elem_id="song-detail")
                remark = gr.Textbox(label="排歌需求／補充說明", lines=3, placeholder="例如：隊長 20:30 後才到，希望排在 DNA 後面。")
                edit_token = gr.State("")
                with gr.Row():
                    save = gr.Button("儲存這首歌的說明", variant="primary")
                    reload_song = gr.Button("重新載入這首歌")
                editor_notice = gr.Markdown("儲存後會標為待套用；排歌或檢查時只重新解析改動的備註。", elem_classes=["hint"])
            with gr.Column(scale=4, min_width=320, elem_id="agent-panel"):
                gr.Markdown("### AI 排歌助理\n用你平常說話的方式提出需求。")
                chat = gr.Chatbot(label="共用對話", height=470)
                prompt = gr.Textbox(label="輸入排歌需求", lines=3, placeholder="把 BTS - DNA 排到 20:30 之後，其他盡量不要動。")
                send = gr.Button("傳送給 AI", variant="primary")
                gr.Examples([["請幫我產生初版舞序"], ["把 BTS - DNA 排到 20:30 之後，其他盡量不要動"], ["幫我檢查目前舞序的衝突"]], inputs=prompt, label="試試這樣說")
                gr.Markdown("**操作方式**\n\n先產生初版舞序，再用對話微調。模糊的歌名或條件會由 Agent 反問確認。\n\n多人共用同一份舞序與對話，畫面每 5 秒更新。", elem_classes=["hint"])
        with gr.Tabs():
            with gr.Tab("衝突與提醒"):
                issues = gr.Dataframe(headers=["類別", "曲目", "說明"], datatype=["str"] * 3,
                                      type="array", interactive=False, wrap=True, max_height=350)
            with gr.Tab("調整前後差異"):
                diffs = gr.Dataframe(headers=["編號", "歌曲", "原天數", "原舞序", "新天數", "新舞序"],
                                     type="array", interactive=False, wrap=True)
            with gr.Tab("目前排歌條件"):
                gr.Markdown("備註條件與對話條件會一起生效。修改單曲說明只替換該曲的備註條件；若對話條件已不適用，可在「演出設定」清除。")
                rules = gr.Dataframe(headers=["來源", "歌曲", "優先級", "條件類型", "參數"],
                                     datatype=["str"] * 5, type="array", interactive=False, wrap=True, max_height=350)
            with gr.Tab("演出設定"):
                cfg = initial["config"]
                cfg_token = gr.State(cfg)
                with gr.Row():
                    start = gr.Textbox(label="開演時間（HH:MM）", value=cfg["start_time"])
                    avg = gr.Number(label="每首平均長度（分鐘）", value=cfg["avg_song_minutes"], minimum=0.1, maximum=60)
                    transition = gr.Number(label="換場時間（分鐘）", value=cfg.get("transition_minutes", 0), minimum=0, maximum=60)
                with gr.Row():
                    gap = gr.Number(label="同成員至少間隔幾首", value=cfg["default_min_gap"], minimum=0, maximum=53, precision=0)
                    after = gr.Number(label="每天第幾首後中場（0 為無）", value=cfg["intermission_after_index"], minimum=0, maximum=54, precision=0)
                    rest = gr.Number(label="中場長度（分鐘）", value=cfg.get("intermission_minutes", 10), minimum=0, maximum=180)
                    days = gr.Radio([1, 2], value=cfg["days"], label="演出天數")
                with gr.Row():
                    save_settings = gr.Button("儲存演出設定", variant="primary")
                    reload_settings = gr.Button("重新載入設定")
                settings_notice = gr.Markdown("設定儲存後請重新產生舞序。預計時間以平均歌長估算；分天時每天從相同開演時間開始。")
                gr.Markdown("#### 對話條件管理")
                confirm_clear = gr.Checkbox(label="確認清除所有對話新增條件與紀錄（保留歌曲備註與現有舞序）")
                clear = gr.Button("清除對話條件與紀錄")
            with gr.Tab("啟動與分享"):
                gr.Markdown("開啟專案的 `啟動排歌UI.ipynb`，依序執行即可。\n\n跨裝置請使用啟動輸出的 **https://…gradio.live** 網址。課程 JupyterLab 程式必須持續執行，重新啟動可能更換網址。\n\n**整合負責：郭又銨** · 課程 qwen3-14b Agent + RealSolver · 共用資料儲存於伺服器。")
        download = gr.File(label="下載舞序 Excel", interactive=False)
        gr.HTML('<div id="footer-note">StageFlow · 讓需求說清楚，讓舞序排得好。</div>')
        timer = gr.Timer(5)
        outputs = [stats, notice, table, issues, diffs, rules, chat]

        def safe_call(fn, *args):
            try:
                return fn(*args)
            except UserInputError as exc:
                raise gr.Error(str(exc)) from exc
            except Exception as exc:
                # Keep full traceback in the course server log for integration.
                import traceback
                traceback.print_exc()
                raise gr.Error(f"操作未完成（{type(exc).__name__}）。請查看 JupyterLab 輸出；原先儲存的資料仍保留。") from exc

        def operation(action, query, selected_day):
            safe_call(service.run, action)
            return render(query, selected_day)

        def send_message(message, query, selected_day):
            safe_call(service.chat, message)
            return "", *render(query, selected_day)

        def save_editor(sid, text, expected, query, selected_day):
            msg = safe_call(service.save_remark, sid, text, expected)
            # Capture exact text in this event: another queued writer cannot
            # change the editor's token without changing the text it displays.
            saved_text = str(text or "").strip()
            return saved_text, saved_text, msg, *render(query, selected_day)

        def select_row(evt: gr.SelectData):
            if not evt.row_value:
                return (gr.skip(),) * 5
            sid = str(evt.row_value[3])
            text, token, info = song_editor(sid)
            return sid, text, token, info, "已載入選取歌曲，可以編輯補充說明。"

        def load_editor(sid):
            return *song_editor(sid), "已載入伺服器最新備註。"

        def config_values():
            current = service.snapshot()["config"]
            return (current["start_time"], current["avg_song_minutes"], current.get("transition_minutes", 0),
                    current["default_min_gap"], current["intermission_after_index"], current.get("intermission_minutes", 10),
                    current["days"], current, "已載入伺服器最新設定。")

        def update_config(*args):
            msg = safe_call(service.save_config, *args[:8])
            return service.snapshot()["config"], msg, *render(args[8], args[9])

        def clear_rules(confirmed, query, selected_day):
            if not confirmed:
                raise gr.Error("請先勾選確認清除對話條件與紀錄。")
            safe_call(service.clear_chat_constraints)
            return False, *render(query, selected_day)

        # Mutations, refreshes, and edit loads share one queue. Timer updates
        # intentionally never touch unsaved text fields or their edit tokens.
        event_args = dict(concurrency_id="shared-workspace", concurrency_limit=1, api_name=False)
        demo.load(render, [search, day], outputs, **event_args)
        demo.load(load_editor, song, [remark, edit_token, detail, editor_notice], **event_args)
        timer.tick(render, [search, day], outputs, show_progress="hidden", **event_args)
        search.submit(render, [search, day], outputs, **event_args)
        search.input(render, [search, day], outputs, trigger_mode="always_last", **event_args)
        day.change(render, [search, day], outputs, **event_args)
        generate.click(lambda q, d: operation("generate", q, d), [search, day], outputs, **event_args)
        adjust.click(lambda q, d: operation("adjust", q, d), [search, day], outputs, **event_args)
        validate.click(lambda q, d: operation("validate", q, d), [search, day], outputs, **event_args)
        send.click(send_message, [prompt, search, day], [prompt, *outputs], **event_args)
        prompt.submit(send_message, [prompt, search, day], [prompt, *outputs], **event_args)
        song.input(load_editor, song, [remark, edit_token, detail, editor_notice], **event_args)
        table.select(select_row, outputs=[song, remark, edit_token, detail, editor_notice], **event_args)
        reload_song.click(load_editor, song, [remark, edit_token, detail, editor_notice], **event_args)
        save.click(save_editor, [song, remark, edit_token, search, day], [remark, edit_token, editor_notice, *outputs], **event_args)
        export.click(lambda: safe_call(service.export_excel), outputs=download, **event_args)
        settings_fields = [start, avg, transition, gap, after, rest, days]
        save_settings.click(update_config, [*settings_fields, cfg_token, search, day], [cfg_token, settings_notice, *outputs], **event_args)
        reload_settings.click(config_values, outputs=[*settings_fields, cfg_token, settings_notice], **event_args)
        clear.click(clear_rules, [confirm_clear, search, day], [confirm_clear, *outputs], **event_args)
    return demo


def launch_app(share=True, port=None, inline=True, auth=None, service=None):
    demo = build_app(service)
    demo.queue(max_size=64, default_concurrency_limit=1)
    demo.launch(share=share, server_name="127.0.0.1", server_port=port,
                inline=inline, inbrowser=False, prevent_thread_lock=inline,
                auth=auth, theme=make_theme(), css=CSS, footer_links=[],
                allowed_paths=[str((Path(__file__).resolve().parent / "data" / "exports").resolve())])
    return demo


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="StageFlow AI 舞序工作台")
    parser.add_argument("--share", action="store_true", help="產生跨裝置暫時分享網址")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    username, password = os.getenv("UI_USERNAME"), os.getenv("UI_PASSWORD")
    if bool(username) != bool(password):
        parser.error("UI_USERNAME 與 UI_PASSWORD 必須同時設定。")
    launch_app(share=args.share, port=args.port, inline=False,
               auth=(username, password) if username and password else None)
