import unicodedata
from google.cloud import vision
from config import SHIFT_HOURS, SHIFT_REPORT, UNCATEGORIZED

HOURS_KEYWORDS = ["rok", "miesiac", "norma", "imie", "nazwisko", "stanowisko",
                  "dzien", "m-ca", "rozpoczecie", "pracy", "zakonczenie",
                  "ilosc", "godzin", "notatka", "podpis"]

REPORT_KEYWORDS = ["stawka", "vat", "netto", "suma", "koncowa", "gg", "bar",
                   "uslugi", "przekaski", "dodatki", "nasza", "wodka",
                   "woda", "23%", "8%", "rach", "zl"]


def strip_polish(text: str) -> str:
    """'Ilość godzin' -> 'ilosc godzin' so keywords match OCR output with diacritics."""
    text = text.lower().replace('ł', 'l')
    return ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))


def classify_text(text: str) -> str:
    text = strip_polish(text)
    hours = sum(k in text for k in HOURS_KEYWORDS)
    report = sum(k in text for k in REPORT_KEYWORDS)
    if hours == report == 0:
        return UNCATEGORIZED
    return SHIFT_HOURS if hours >= report else SHIFT_REPORT


class VisionService:
    def __init__(self):
        self._client = vision.ImageAnnotatorClient()

    def categorize_image(self, content: bytes) -> str:
        """
        Categorizes the image based on detected text keywords.
        """
        image = vision.Image(content=content)
        response = self._client.document_text_detection(image=image)
        if response.error.message:
            raise ValueError(f"Vision API error: {response.error.message}")

        text = response.full_text_annotation.text
        category = classify_text(text)
        if category == UNCATEGORIZED:
            print(f"DEBUG: Uncategorized text found: {text[:200]}...")
        return category


if __name__ == "__main__":
    assert strip_polish("Ilość godzin, Usługi, Końcowa") == "ilosc godzin, uslugi, koncowa"
    assert classify_text("Rok 2026 Miesiąc MARZEC Imię i Nazwisko Rozpoczęcie pracy Ilość godzin 8") == SHIFT_HOURS
    assert classify_text("Stawka VAT Netto 23% 16 825,20 zł 8% 6 376,85 zł GG - USŁUGI Suma końcowa") == SHIFT_REPORT
    assert classify_text("hello") == UNCATEGORIZED
    print("ok")
