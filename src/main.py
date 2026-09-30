import datetime
import itertools
import os
import functions_framework
from dateutil.relativedelta import relativedelta
from config import validate_config, SHIFT_HOURS, SHIFT_REPORT, SPREADSHEET_ID
from services import DriveService, VisionService, LLMService, StorageService, EmailService, SheetsService
from utils.parser import to_jpeg

class PipelineProcessor:
    """
    Orchestrates ingestion, classification, and analysis.
    - Uses Vision API for categorization
    - Uses Gemini LLM for detailed analysis
    """
    def __init__(self, target: datetime.datetime):
        self.target = target
        self.month_year = target.strftime("%B%Y").lower()
        self.drive = DriveService()
        self.vision = VisionService()
        self.llm = LLMService()
        self.storage = StorageService()
        self.failed = []  # (file_name, reason) for files skipped or needing review

    def run(self) -> list:
        print("Starting ingestion from Google Drive...")
        files = self.drive.list_images()

        if not files:
            print("No image files found.")
            return []

        all_results = []

        for file in files:
            file_id, file_name = file['id'], file['name']
            print(f"Processing: {file_name}")

            try:
                content = to_jpeg(self.drive.download_file(file_id))
                upload_filename = os.path.splitext(file_name)[0].lower() + '.jpeg'
                existing_path = self.storage.find_file_in_month(upload_filename, self.month_year)

                if existing_path:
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
                return f"report is for {result['date']:%Y-%m-%d}, not {self.month_year} - skipped", False
        else:
            if (result['year'], result['month']) != target:
                return f"hours sheet of {result['name']} is for {result['month']:02d}/{result['year']}, not {self.month_year} - skipped", False
            day_sum = sum(d['hours_decimal'] for d in result['data'])
            if result['total'] and abs(day_sum - result['total']) > 1.0:
                return f"hours sheet of {result['name']}: days add up to {day_sum:.2f} h but Razem says {result['total']:.2f} h - please verify", True
        return '', True


def run_pipeline():
    """Processes the previous month and writes its sheet. Returns (sheet_name, reports, hours_data, failed)."""
    validate_config()
    target = datetime.datetime.now() - relativedelta(months=1)
    processor = PipelineProcessor(target)
    sheet_name = processor.month_year
    results = processor.run()

    hours_data = [r for r in results if r['type'] == SHIFT_HOURS]
    reports = sorted((r for r in results if r['type'] == SHIFT_REPORT), key=lambda r: r['date'])
    print(f"Processed {len(hours_data)} shift-hours files and {len(reports)} shift-reports. Failed: {len(processor.failed)}")

    if results:
        SheetsService(SPREADSHEET_ID).update_monthly_sheet(sheet_name, reports, hours_data)

    return sheet_name, reports, hours_data, processor.failed


def coverage_gaps(reports: list, hours_data: list) -> tuple:
    """
    Returns (days with hours but no report, days with a report but no hours).
    Either usually means a photo is missing from the Drive folder.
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
    email_notifier = EmailService()
    try:
        print("Pipeline triggered.")
        email_notifier.send_email(
            subject="Monthly Financial Report - Ingestion Started",
            message_body="The <b>Automated Financial Agent</b> has started the monthly process."
        )

        sheet_name, reports, hours_data, failed = run_pipeline()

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
    sheet_name, reports, hours_data, failed = run_pipeline()
    for name, reason in failed:
        print(f"FAILED: {name}: {reason}")
    no_report, no_hours = coverage_gaps(reports, hours_data)
    if no_report:
        print(f"Hours logged but no report found for days: {format_days(no_report)}")
    if no_hours:
        print(f"Report found but no hours logged for days: {format_days(no_hours)}")
    print(f"DONE locally. Sheet '{sheet_name}': {len(reports)} reports, {len(hours_data)} hours sheets.")
