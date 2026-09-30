import os
from dotenv import load_dotenv

load_dotenv()

GOOGLE_DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
DATA_BUCKET = os.getenv("DATA_BUCKET")
SMTP_SERVER = os.getenv("SMTP_SERVER")
SMTP_PORT = int(os.getenv("SMTP_PORT") or 587)
SENDER_EMAIL = os.getenv("SENDER_EMAIL")
RECEIVER_EMAIL = os.getenv("RECEIVER_EMAIL")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

SHIFT_HOURS = "shift-hours"
SHIFT_REPORT = "shift-report"
UNCATEGORIZED = "uncategorized"

REQUIRED = ["GOOGLE_DRIVE_FOLDER_ID", "DATA_BUCKET", "SMTP_SERVER", "SENDER_EMAIL",
            "RECEIVER_EMAIL", "EMAIL_PASSWORD", "SPREADSHEET_ID", "GEMINI_API_KEY"]


def validate_config():
    missing = [name for name in REQUIRED if not globals()[name]]
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
