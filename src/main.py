import datetime
import itertools
import os
import sys
from difflib import SequenceMatcher
import functions_framework
from dateutil.relativedelta import relativedelta
from config import validate_config, SHIFT_HOURS, SHIFT_REPORT, UNCATEGORIZED, SPREADSHEET_ID
from services import UploadsService, VisionService, LLMService, StorageService, EmailService, SheetsService
from services.llm_service import BUSINESS_DAY_START_HOUR
from services.vision_service import strip_polish
from utils.parser import to_jpeg

WEEKDAYS = ['poniedzialek', 'wtorek', 'sroda', 'czwartek', 'piatek', 'sobota', 'niedziela']


class PipelineProcessor:
    """
    Orchestrates ingestion, classification, and analysis.
    - Uses Vision API for categorization
    - Uses Gemini LLM for detailed analysis
    """
    def __init__(self, target: datetime.datetime):
        self.target = target
        self.month_year = target.strftime("%B%Y").lower()
        self.uploads = UploadsService()
        self.vision = VisionService()
        self.llm = LLMService()
        self.storage = StorageService()
        self.failed = []  # (file_name, reason) for files skipped or needing review

    def run(self) -> list:
        print(f"Starting ingestion of {self.target:%Y-%m} uploads...")
        files = self.uploads.list_images(f"{self.target:%Y-%m}")

        if not files:
            print("No image files found.")
            return []

        all_results = []
        seen = set()  # the same photo is often uploaded twice

        for file in files:
            file_id, file_name = file['id'], file['name']
            checksum = file.get('md5Checksum') or file_id
            if checksum in seen:
                print(f"Skipping duplicate upload: {file_name}")
                continue
            print(f"Processing: {file_name}")

            try:
                content = to_jpeg(self.uploads.download_file(file_id))
                upload_filename = os.path.splitext(file_name)[0].lower() + '.jpeg'
                existing_path = self.storage.find_file_in_month(upload_filename, self.month_year)

                # An uncategorized archive copy gets another Vision pass instead of staying unrecognized forever
                if existing_path and f"/{UNCATEGORIZED}/" not in existing_path:
                    print(f"File {file_name} already exists in GCS at: {existing_path}. Skipping classification/upload.")
                    category = existing_path.split('/')[1]
                else:
                    category = self.vision.categorize_image(content)
                    print(f"Category: {category}")
                    self.storage.upload_image(content, upload_filename, category, self.month_year, 'image/jpeg')

                if category == SHIFT_HOURS:
                    result = self.llm.analyze_shift_hours(content)
                    print(f"Analysis for {file_name} completed. Found {len(result['data'])} records.")
                elif category == SHIFT_REPORT:
                    result = self.llm.analyze_shift_report(content)
                    print(f"Analysis for report {file_name} completed. Date: {result['date_str']}")
                else:
                    self.failed.append((file_name, "not recognized as shift report or hours sheet"))
                    continue

                seen.add(checksum)  # only after a successful read, so a failed copy still lets its duplicate try
                result['file'] = file_name
                issue, keep = self._check(result)
                if issue:
                    self.failed.append((file_name, issue))
                if keep:
                    all_results.append(result)

            except Exception as e:
                print(f"Skipping {file_name}: {e}")
                self.failed.append((file_name, str(e)))

        return all_results

    def _check(self, result: dict) -> tuple:
        """Returns (issue, keep); results from another month are dropped, total mismatches only flagged."""
        target = (self.target.year, self.target.month)
        if result['type'] == SHIFT_REPORT:
            if (result['date'].year, result['date'].month) != target:
                misread = result['date'].year
                if result['date'].month == self.target.month and fix_misread_year(result, self.target.year):
                    return f"report for {result['date']:%Y-%m-%d} was read as year {misread} - corrected, please verify", True
                return f"report is for {result['date']:%Y-%m-%d}, not {self.month_year} - skipped", False
        else:
            if (result['year'], result['month']) != target:
                return f"hours sheet of {result['name']} is for {result['month']:02d}/{result['year']}, not {self.month_year} - skipped", False
            day_sum = sum(d['hours_decimal'] for d in result['data'])
            if result['total'] and abs(day_sum - result['total']) > 1.0:
                return f"hours sheet of {result['name']}: days add up to {day_sum:.2f} h but Razem says {result['total']:.2f} h - please verify", True
        return '', True


def run_pipeline(target: datetime.datetime = None):
    """Processes target's month (default: previous month) and writes its sheet. Returns (sheet_name, reports, hours_data, failed)."""
    validate_config()
    target = target or datetime.datetime.now() - relativedelta(months=1)
    processor = PipelineProcessor(target)
    sheet_name = processor.month_year
    results = processor.run()

    hours_data = [r for r in results if r['type'] == SHIFT_HOURS]
    processor.failed += merge_names(hours_data)
    reports = sorted((r for r in results if r['type'] == SHIFT_REPORT), key=lambda r: r['date'])
    print(f"Processed {len(hours_data)} shift-hours files and {len(reports)} shift-reports. Failed: {len(processor.failed)}")

    if results:
        SheetsService(SPREADSHEET_ID).update_monthly_sheet(sheet_name, reports, hours_data)

    return sheet_name, reports, hours_data, processor.failed


def fix_misread_year(report: dict, year: int) -> bool:
    """
    Moves a report to `year` when its printed weekday fits that year, i.e. the faded year digits were misread ('2020').
    A real report from the same month of another year has a different weekday and is left alone.
    """
    try:
        date = report['date'].replace(year=year)
    except ValueError:  # 29 February
        return False
    printed = date + datetime.timedelta(days=1) if date.hour < BUSINESS_DAY_START_HOUR else date
    if not strip_polish(report['date_str']).startswith(WEEKDAYS[printed.weekday()]):
        return False
    report['date'] = date
    return True


def same_sheet(a: dict, b: dict) -> bool:
    """Two photos of one hours sheet: the name is read nearly alike ('Łapiński' / 'Łapuszyński') and the same days are worked."""
    x, y = strip_polish(a['name']).split(), strip_polish(b['name']).split()
    ratio = lambda p, q: SequenceMatcher(None, p, q).ratio()
    if len(x) < 2 or len(y) < 2 or ratio(x[0], y[0]) < 0.8 or ratio(x[-1], y[-1]) < 0.6:
        return False
    days_a, days_b = ({d['day'] for d in h['data'] if d['hours_decimal']} for h in (a, b))
    return len(days_a & days_b) >= 0.8 * len(days_a | days_b)


def merge_names(hours_data: list) -> list:
    """Gives a second photo of a sheet, read with a different name, the first read's name. Returns (file, note) for the email."""
    kept, notes = [], []
    for h in hours_data:
        match = next((k for k in kept if k['name'] != h['name'] and same_sheet(k, h)), None)
        if match:
            notes.append((h['file'], f"read as {h['name']}, looks like the same sheet as {match['file']} - merged into {match['name']}, please verify"))
            h['name'] = match['name']
        else:
            kept.append(h)
    return notes


def coverage_gaps(reports: list, hours_data: list) -> tuple:
    """
    Returns (days with hours but no report, days with a report but no hours).
    Either usually means a photo is missing from the uploads.
    """
    worked = {s['day'] for h in hours_data for s in h['data'] if s['hours_decimal']}
    reported = {r['date'].day for r in reports}
    return sorted(worked - reported), sorted(reported - worked)


def format_days(days: list) -> str:
    """[1, 2, 3, 5] -> '1-3, 5'"""
    groups = [[d for _, d in g] for _, g in itertools.groupby(enumerate(days), lambda x: x[1] - x[0])]
    return ", ".join(f"{g[0]}-{g[-1]}" if len(g) > 1 else str(g[0]) for g in groups)


@functions_framework.http
def main_handler(request):
    # ?month=YYYY-MM re-runs a given month, default previous month
    month = request.args.get('month')
    try:
        target = datetime.datetime.strptime(month, "%Y-%m") if month else None
    except ValueError:
        return f"Invalid month {month!r}, expected YYYY-MM", 400

    email_notifier = EmailService()
    try:
        print("Pipeline triggered.")
        email_notifier.send_email(
            subject="Monthly Financial Report - Ingestion Started",
            message_body="The <b>Automated Financial Agent</b> has started the monthly process."
        )

        sheet_name, reports, hours_data, failed = run_pipeline(target)

        failed_html = ""
        if failed:
            failed_html = "<br><b>Files needing attention:</b><br>" + "".join(
                f"- {name}: {reason}<br>" for name, reason in failed
            )

        if not reports and not hours_data:
            raise RuntimeError(f"No data extracted from any image.{failed_html}")

        no_report, no_hours = coverage_gaps(reports, hours_data)
        missing_html = ""
        if no_report:
            missing_html += f"<br><b>Hours logged but no report found for days:</b> {format_days(no_report)}<br>"
        if no_hours:
            missing_html += f"<br><b>Report found but no hours logged for days:</b> {format_days(no_hours)}<br>"

        sheet_url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}"
        email_notifier.send_email(
            subject=f"Monthly Report Completed - {sheet_name}",
            message_body=f"""
            Ingestion and analysis finished.<br><br>
            <b>Summary:</b><br>
            - Reports found: {len(reports)}<br>
            - Employee records: {len(hours_data)}<br>
            {missing_html}
            {failed_html}<br>
            View results here: <a href="{sheet_url}">Google Sheet</a>
            """
        )

        return "Process completed successfully", 200

    except Exception as e:
        print(f"ERROR: {e}")
        email_notifier.send_email(
            subject="ALERT: Monthly Financial Report Failed",
            message_body=f"Failed with error: <b>{e}</b><br><br>Please check Google Cloud console logs."
        )
        return f"Error: {e}", 500


if __name__ == "__main__":
    # python main.py [YYYY-MM] - re-runs a given month, default previous month
    target = datetime.datetime.strptime(sys.argv[1], "%Y-%m") if len(sys.argv) > 1 else None
    sheet_name, reports, hours_data, failed = run_pipeline(target)
    for name, reason in failed:
        print(f"FAILED: {name}: {reason}")
    no_report, no_hours = coverage_gaps(reports, hours_data)
    if no_report:
        print(f"Hours logged but no report found for days: {format_days(no_report)}")
    if no_hours:
        print(f"Report found but no hours logged for days: {format_days(no_hours)}")
    print(f"DONE locally. Sheet '{sheet_name}': {len(reports)} reports, {len(hours_data)} hours sheets.")
