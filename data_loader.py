import json
import re
from pathlib import Path
import openpyxl
from config import DATA_DIR
def clean_name(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    # 移除人名括號，例如 (M001) -> M001
    s = re.sub(r"^[(\（]+|[)\）]+$", "", s).strip()
    return s
def load_excel_data(excel_path: Path | None = None):
    if excel_path is None:
        xlsx_files = [p for p in DATA_DIR.glob("*.xlsx") if not p.name.startswith("~$")]
        if not xlsx_files:
            raise FileNotFoundError(f"No .xlsx file found in {DATA_DIR}")
        excel_path = xlsx_files[0]
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    roster_sheet = wb["名單"]
    survey_sheet = wb["調查"]
    songs = []
    name_to_id = {}
    idx = 1
    for r in range(1, roster_sheet.max_row + 1):
        raw_song = roster_sheet.cell(r, 1).value
        if not raw_song or not str(raw_song).strip():
            continue
        song_name = str(raw_song).strip()
        members = []
        for c in range(4, 12):
            m = clean_name(roster_sheet.cell(r, c).value)
            if m and m not in members:
                members.append(m)
        leader = clean_name(roster_sheet.cell(r, 12).value)
        if leader and leader not in members:
            members.append(leader)
        song_id = f"S{idx:02d}"
        idx += 1
        name_to_id[song_name] = song_id
        songs.append({
            "song_id": song_id,
            "song_name": song_name,
            "members": members,
            "leader": leader or None,
            "duration_sec": 240,
            "day": 1,
        })
    remarks = []
    unmatched = []
    for r in range(1, survey_sheet.max_row + 1):
        raw_song = survey_sheet.cell(r, 1).value
        raw_req = survey_sheet.cell(r, 4).value
        if not raw_song or not str(raw_song).strip():
            continue
        song_name = str(raw_song).strip()
        remark_text = str(raw_req).strip() if raw_req is not None else ""
        song_id = name_to_id.get(song_name)
        if not song_id:
            unmatched.append(song_name)
        remarks.append({
            "song_id": song_id,
            "song_name": song_name,
            "raw_remark": remark_text,
        })
    return songs, remarks, unmatched
if __name__ == "__main__":
    songs, remarks, unmatched = load_excel_data()
    with open(DATA_DIR / "songs.json", "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)
    with open(DATA_DIR / "raw_remarks.json", "w", encoding="utf-8") as f:
        json.dump(remarks, f, ensure_ascii=False, indent=2)
    print(f"Loaded {len(songs)} songs -> data/songs.json")
    print(f"Loaded {len(remarks)} remarks -> data/raw_remarks.json")
    print(f"Unmatched songs in 調查: {unmatched}")
    print("Sample song:", json.dumps(songs[0], ensure_ascii=False))
    print("Sample remark:", json.dumps(remarks[1], ensure_ascii=False))
