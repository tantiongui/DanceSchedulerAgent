"""Read-only course environment check; does not start or download an LLM."""
import importlib.metadata
import platform
import sys


def check_environment(check_model=True):
    from config import LLM_BASE_URL, PRIMARY_MODEL
    print(f"Python: {platform.python_version()} ({sys.executable})")
    ok = True
    for name in ("gradio", "openai", "pydantic", "openpyxl"):
        try:
            version = importlib.metadata.version(name)
            print(f"[OK] {name}: {version}")
            if name == "gradio" and int(version.split('.')[0]) != 6:
                print("[需要更新] 本 UI 使用 Gradio 6，請執行 Notebook 的套件安裝格。")
                ok = False
        except importlib.metadata.PackageNotFoundError:
            print(f"[缺少套件] {name}")
            ok = False
    print(f"課程 API: {LLM_BASE_URL}")
    print(f"模型: {PRIMARY_MODEL}")
    if check_model:
        try:
            from openai import OpenAI
            from config import LLM_API_KEY
            client = OpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY, timeout=8, max_retries=0)
            models = [model.id for model in client.models.list().data]
            print("可用模型:", ", ".join(models))
            if PRIMARY_MODEL not in models:
                print("[模型名稱不符] 請設定 LLM_MODEL 為上面列出的實際名稱，然後重新啟動 kernel。")
                ok = False
            else:
                print("[OK] 課程模型服務可連線。")
        except Exception as exc:
            print(f"[無法連線] {type(exc).__name__}: {exc}")
            print("請確認目前是課程伺服器的 kernel，且課程 vLLM 服務已啟動。")
            ok = False
    print("\n檢查通過。" if ok else "\n請依提示處理。模型離線時仍可開 UI、編輯備註與用現有快取排歌。")
    return ok


if __name__ == "__main__":
    check_environment()
