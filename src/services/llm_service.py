import json
import datetime
from google import genai
from google.genai import types
from config import GEMINI_API_KEY, SHIFT_HOURS, SHIFT_REPORT
from utils.parser import parse_polish_date

# Reports print after midnight when the shift closes; anything printed before this hour
# belongs to the previous business day (e.g. "02 sierpnia 02:18" is the shift of 1 August).
BUSINESS_DAY_START_HOUR = 6

SHIFT_REPORT_PROMPT = """You are extracting data from a photo of a Polish end-of-day cash register report.

Your task:
Read the image carefully and return ONLY valid JSON in exactly this structure:
{
  "netto_8": number,
  "netto_23": number,
  "tips": number,
  "date": "YYYY-MM-DD HH:MM",
  "date_str": "human readable date"
}

Rules:
1. The image may be rotated, skewed, partially cropped, low quality, shadowed, or photographed at an angle. Mentally rotate and interpret it before extracting data.
2. The photo often shows SEVERAL reports lying on top of each other. Extract data from ONE report only: the main report in the foreground whose VAT summary table ("Stawka / VAT / Netto") and printed date line are fully visible. Ignore every other report, even if some of its values or its date are readable at the edges or underneath. All four values must come from that same report.
3. Common labels:
   - "Stawka" = VAT rate
   - "Netto" = net amount
   - "Suma końcowa" = final sum
   - "poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela" = weekday
4. "netto_23": the "Netto" column value in the VAT summary row with rate 23%.
5. "netto_8": the "Netto" column value in the VAT summary row with rate 8%.
   - The report is printed on continuous paper and may break across pages: the 8% row can appear below a repeated page header ("Od  Sprzedaż  Op.Kasowe"). It still belongs to the same VAT summary.
   - If the report truly has no 8% row, use 0.
6. "tips": the amount in the row "GG - USŁUGI" of the sales group table ("Grupa / Obrót Razem"), NOT from the VAT summary.
   - OCR variants: "GG - USLUGI", "GG-USLUGI", "GG USŁUGI", "GG USLUGI".
   - If that row is not present in the main report, use 0.
7. The date is the printed line directly below the VAT summary, e.g. "sobota, 28 marca 2026 01:44". Convert it to:
   - "date": "2026-03-28 01:44"
   - "date_str": the original text as printed on the report
8. Numbers use Polish formatting: "6 376,85 zł" -> 6376.85, "16 825,20 zł" -> 16825.20, "463,00 zł" -> 463.00.
9. Ignore VAT tax amounts, guest count ("Il.gości"), receipt count ("Il.rach."), payment totals ("KARTA", "GOTÓWKA", "GRATIS"), and small thermal receipts titled "Raport X".
10. Return numeric fields as JSON numbers, not strings. Return ONLY raw JSON. No markdown, no comments, no explanation.

Example of expected output:
{"netto_8": 6376.85, "netto_23": 16825.20, "tips": 463.0, "date": "2026-03-28 01:44", "date_str": "sobota, 28 marca 2026 01:44"}"""

SHIFT_HOURS_PROMPT = """You are extracting data from a photo of a handwritten Polish monthly employee work-time sheet.

Your task:
Read the image carefully and return ONLY valid JSON in exactly this structure:
{
  "name": "Employee full name",
  "month": 8,
  "year": 2026,
  "total_raw": "raw text of the Razem total",
  "total_decimal": 0.0,
  "data": [
    {"day": 1, "hours_raw": "raw hours text", "hours_decimal": 0.0}
  ]
}

Rules:
1. The image may be rotated (often 90 degrees), skewed, shadowed, photographed at an angle, or low quality. Mentally rotate and interpret it before extracting data.
2. Labels:
   - "Rok" = year
   - "Miesiąc" = month
   - "Imię i Nazwisko" = employee full name
   - "Stanowisko" = job position (ignore)
   - "Dzień m-ca" = day of month
   - "Rozpoczęcie pracy" = start time, "Zakończenie pracy" = end time
   - "Ilość godzin" = worked hours
   - "Notatka" = note, "Podpis" = signature
   - "Razem" = total
3. "name": from "Imię i Nazwisko", as written.
4. "month": the month as a NUMBER 1-12. The field may be a Polish month name in any case or grammatical form ("sierpień", "SIERPIEN", "Sierpnia", "lipiec", "LIPIEC") or a Roman numeral ("VII" = 7, "VIII" = 8).
   Polish months: styczeń 1, luty 2, marzec 3, kwiecień 4, maj 5, czerwiec 6, lipiec 7, sierpień 8, wrzesień 9, październik 10, listopad 11, grudzień 12.
5. "year": from "Rok", as a number.
6. Use ONLY the "Ilość godzin" column as the source for daily hours. Do NOT calculate hours from start/end times unless the "Ilość godzin" cell is empty while start and end times are clearly filled in.
7. Different employees write hours in different notations. Decide per value:
   - Comma or dot = DECIMAL hours: "14,75" -> 14.75, "12,5h" -> 12.5, "13.25" -> 13.25, "8" -> 8.0.
   - Colon = hours:minutes: "13:16" -> 13h16m -> 13.27, "10:37" -> 10.62, "6:30" -> 6.5.
   - Raised/superscript minutes written above and after the hours (like "11³⁸"), or a slash ("11/38"), or a space ("11 38") = hours and minutes: "11³⁸" -> 11.63, "12³⁰" -> 12.5, "11¹⁵" -> 11.25.
     Tall handwritten "1" strokes can look like slashes; "1138" with smaller raised "38" means 11h38m.
   - Explicit units: "13h 15min" -> 13.25, "8h 30m" -> 8.5, "14h" -> 14.0.
   Convert minutes to decimal hours as minutes/60, rounded to 2 decimals.
   Put the text as seen (use "/" for raised minutes, e.g. "11/38") in "hours_raw" and the converted number in "hours_decimal".
8. Crossed-out or scribbled-over values do not count. If a crossed-out cell has a corrected value written next to it (above, beside, or in the "Notatka" column for that day), use the correction. If there is no correction, the day has 0 hours.
9. If a row has no work hours, a dash, is blank, or clearly indicates no shift: "hours_raw": "", "hours_decimal": 0.0.
10. Include all days 1 through 31 in order.
11. Ignore notes in "Notatka" (e.g. "zapomniałam się zalogować", "Remanent") except as allowed in rule 8, signatures, and handwritten running subtotals written in the margins outside the table (e.g. "85h22m", "68,25h").
12. "total_raw" / "total_decimal": the value in the "Razem" cell as written, converted with rule 7. If it is crossed out and rewritten nearby, use the rewritten value. If there is no total, use "" and 0.0.
13. If a value is unclear, choose the most likely reading based on the sheet structure, the start/end times on the same row, and handwriting consistency across nearby rows.
14. Return ONLY raw JSON. No markdown, no comments, no explanation.

Example output:
{
  "name": "BOŻENA LAMBOJ",
  "month": 3,
  "year": 2026,
  "total_raw": "243,85",
  "total_decimal": 243.85,
  "data": [
    {"day": 1, "hours_raw": "", "hours_decimal": 0.0},
    {"day": 2, "hours_raw": "14,75", "hours_decimal": 14.75},
    {"day": 3, "hours_raw": "11/27", "hours_decimal": 11.45}
  ]
}"""


class LLMService:
    """
    Gemini LLM service for analyzing shift hours and shift reports.
    Raises ValueError when the image can't be turned into usable data.
    """

    def __init__(self):
        self.client = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=6, initial_delay=5, max_delay=60))
        )
        self.model = 'gemini-3-flash-preview'
        self.config = types.GenerateContentConfig(
            response_mime_type="application/json",
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)
        )

    def _ask(self, content: bytes, prompt: str) -> dict:
        response = self.client.models.generate_content(
            model=self.model,
            contents=[types.Part.from_bytes(data=content, mime_type="image/jpeg"), prompt],
            config=self.config
        )
        print(f"LLM Response: {response.text[:200]}")
        # raw_decode tolerates trailing junk after the JSON object, which the model occasionally emits
        data, _ = json.JSONDecoder().raw_decode(response.text.strip())
        if not isinstance(data, dict):
            raise ValueError(f"LLM returned {type(data).__name__}, expected JSON object")
        return data

    def analyze_shift_hours(self, content: bytes) -> dict:
        """
        Returns {'type': 'shift-hours', 'name', 'month': int, 'year': int, 'total': float,
                 'data': [{'day': int, 'hours_raw': str, 'hours_decimal': float}, ...]}
        """
        data = self._ask(content, SHIFT_HOURS_PROMPT)
        days = [
            {
                'day': int(d['day']),
                'hours_raw': str(d.get('hours_raw') or ''),
                'hours_decimal': float(d.get('hours_decimal') or 0.0)
            }
            for d in data.get('data') or []
        ]
        name = ' '.join((data.get('name') or '').split()).title()
        if not name or not any(d['hours_decimal'] for d in days):
            raise ValueError(f"shift-hours sheet unreadable (name={name!r}, days with hours={sum(1 for d in days if d['hours_decimal'])})")
        try:
            month, year = int(data.get('month')), int(data.get('year'))
        except (TypeError, ValueError):
            raise ValueError(f"shift-hours sheet month/year unreadable (month={data.get('month')!r}, year={data.get('year')!r})")
        return {
            'type': SHIFT_HOURS,
            'name': name,
            'month': month,
            'year': year,
            'total': float(data.get('total_decimal') or 0.0),
            'data': days
        }

    def analyze_shift_report(self, content: bytes) -> dict:
        """
        Returns {'type': 'shift-report', 'netto_8', 'netto_23', 'netto_sum', 'tips',
                 'date': business-day datetime, 'date_str': printed date text}
        """
        data = self._ask(content, SHIFT_REPORT_PROMPT)
        date_str = data.get('date_str') or ''
        try:
            printed = datetime.datetime.strptime(str(data.get('date')), "%Y-%m-%d %H:%M")
        except ValueError:
            printed = parse_polish_date(date_str)
        if printed is None:
            raise ValueError(f"shift-report date unreadable (date={data.get('date')!r}, date_str={date_str!r})")

        netto_8 = float(data.get('netto_8') or 0.0)
        netto_23 = float(data.get('netto_23') or 0.0)
        return {
            'type': SHIFT_REPORT,
            'netto_8': netto_8,
            'netto_23': netto_23,
            'netto_sum': round(netto_8 + netto_23, 2),
            'tips': float(data.get('tips') or 0.0),
            'date': business_date(printed),
            'date_str': date_str or printed.strftime("%Y-%m-%d %H:%M")
        }


def business_date(printed: datetime.datetime) -> datetime.datetime:
    """Report printed after midnight closes the previous day's shift."""
    if printed.hour < BUSINESS_DAY_START_HOUR:
        return printed - datetime.timedelta(days=1)
    return printed
