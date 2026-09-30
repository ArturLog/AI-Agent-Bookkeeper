import io, json, os, sys, datetime
from unittest import mock
os.environ.update(GOOGLE_DRIVE_FOLDER_ID="f", DATA_BUCKET="b", SMTP_SERVER="s", SENDER_EMAIL="a@x", RECEIVER_EMAIL="r@x", EMAIL_PASSWORD="p", SPREADSHEET_ID="sid", GEMINI_API_KEY="k", SMTP_PORT="")
# Offline end-to-end check: Google APIs and Gemini are mocked. Run: python tests/smoke_test.py
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PIL import Image
import pillow_heif
from utils.parser import to_jpeg, parse_polish_date

# HEIC -> JPEG
buf = io.BytesIO(); Image.new("RGB", (64, 64), "red").save(buf, format="HEIF")
jpg = to_jpeg(buf.getvalue()); assert Image.open(io.BytesIO(jpg)).format == "JPEG"
assert parse_polish_date("sobota, 28 marca 2026 01:44") == datetime.datetime(2026, 3, 28, 1, 44)
assert parse_polish_date("28 foo 2026 01:44") is None

import main
target = datetime.datetime.now() - main.relativedelta(months=1)
last = target.strftime("%B%Y").lower()
# printed 01:44 on the 6th -> business day 5th
report_json = {"netto_8": 6376.85, "netto_23": 16825.2, "tips": 463, "date": f"{target:%Y-%m}-06 01:44", "date_str": "x"}
hours_json = {"name": "JAN  KOWALSKI", "month": target.month, "year": target.year, "total_decimal": 11.42,
              "data": [{"day": "5", "hours_raw": "11/25", "hours_decimal": 11.42}, {"day": 6, "hours_raw": "", "hours_decimal": None}]}
old_hours_json = dict(hours_json, month=(target.month - 2) % 12 + 1)   # previous month's sheet left in the folder
bad_total_json = dict(hours_json, name="Anna Nowak", total_decimal=20.0)

files = [{"id": "1", "name": "IMG_1.HEIC", "mimeType": "image/heic"}, {"id": "2", "name": "hours.jpg", "mimeType": "image/jpeg"},
         {"id": "3", "name": "cat.png", "mimeType": "image/png"}, {"id": "4", "name": "old.jpg", "mimeType": "image/jpeg"},
         {"id": "5", "name": "anna.jpg", "mimeType": "image/jpeg"}]
cats = {"1": "shift-report", "2": "shift-hours", "3": "uncategorized", "4": "shift-hours", "5": "shift-hours"}
current = {}
drive = mock.Mock(list_images=lambda: files, download_file=lambda fid: current.update(fid=fid) or buf.getvalue())
vision = mock.Mock(categorize_image=lambda c: cats[current["fid"]])
storage = mock.Mock(find_file_in_month=mock.Mock(return_value=None))
def gen(**kwargs):
    reply = {"1": report_json, "2": hours_json, "4": old_hours_json, "5": bad_total_json}[current["fid"]]
    return mock.Mock(text=json.dumps(reply) + "\n}")   # trailing junk, as Gemini sometimes emits
sheets = mock.Mock()
def run():
    with mock.patch.object(main, "DriveService", return_value=drive), mock.patch.object(main, "VisionService", return_value=vision), \
         mock.patch.object(main, "StorageService", return_value=storage), mock.patch.object(main, "SheetsService", return_value=sheets), \
         mock.patch("google.genai.Client") as GM:
        GM.return_value.models.generate_content.side_effect = gen
        return main.run_pipeline()
name, reports, hours, failed = run()

assert storage.find_file_in_month.call_args_list[0].args == ("img_1.jpeg", last)
assert reports[0]["netto_sum"] == 23202.05 and reports[0]["date"].day == 5, reports
assert hours[0]["name"] == "Jan Kowalski"
assert hours[0]["data"] == [{"day": 5, "hours_raw": "11/25", "hours_decimal": 11.42}, {"day": 6, "hours_raw": "", "hours_decimal": 0.0}]
assert [h["name"] for h in hours] == ["Jan Kowalski", "Anna Nowak"], hours   # old month dropped, bad total kept
assert failed[0] == ("cat.png", "not recognized as shift report or hours sheet")
assert failed[1][0] == "old.jpg" and "skipped" in failed[1][1], failed
assert failed[2][0] == "anna.jpg" and "Razem" in failed[2][1], failed
sheets.update_monthly_sheet.assert_called_once()

# bad LLM output -> file reported as failed, not silent zeros
hours_json = {"name": "", "data": []}; files[:] = files[1:2]
_, r, h, failed = run()
assert not r and not h and "unreadable" in failed[0][1]

assert main.coverage_gaps(reports, hours) == ([], [])   # day 5 has both hours and a report
report_day6 = dict(reports[0], date=reports[0]["date"].replace(day=6))
assert main.coverage_gaps([report_day6], hours) == ([5], [6])
assert main.format_days([1, 2, 3, 5, 17, 18]) == "1-3, 5, 17-18"
assert main.format_days([]) == ""

from services.llm_service import business_date
assert business_date(datetime.datetime(2026, 9, 1, 0, 20)) == datetime.datetime(2026, 8, 31, 0, 20)
assert business_date(datetime.datetime(2026, 8, 31, 22, 0)).day == 31

# Sheets row building with real SheetsService logic
from services import sheets_service
svc = mock.MagicMock()
svc.spreadsheets.return_value.get.return_value.execute.return_value = {"sheets": [{"properties": {"title": name, "sheetId": 7}}]}
with mock.patch.object(sheets_service, "build", return_value=svc), mock.patch("google.auth.default", return_value=(None, None)):
    dup = {"name": "JAN KOWALSKI", "data": [{"day": 5, "hours_decimal": 11.42}]}
    sheets_service.SheetsService("sid").update_monthly_sheet(name, reports, [dup, dup])   # same sheet photographed twice
rows = svc.spreadsheets.return_value.values.return_value.update.call_args.kwargs["body"]["values"]
assert rows == [["Day", "Tips", "Netto 23%", "Netto 8%", "Total Netto", "JAN KOWALSKI"], [5, 463.0, 16825.2, 6376.85, 23202.05, 11.42]], rows
print("SMOKE OK")
