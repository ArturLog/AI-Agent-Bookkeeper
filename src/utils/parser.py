import datetime
import io
from PIL import Image, ImageOps
import pillow_heif

pillow_heif.register_heif_opener()

POLISH_MONTHS = {
    'styczeń': 1, 'stycznia': 1,
    'luty': 2, 'lutego': 2,
    'marzec': 3, 'marca': 3,
    'kwiecień': 4, 'kwietnia': 4,
    'maj': 5, 'maja': 5,
    'czerwiec': 6, 'czerwca': 6,
    'lipiec': 7, 'lipca': 7,
    'sierpień': 8, 'sierpnia': 8,
    'wrzesień': 9, 'września': 9,
    'październik': 10, 'października': 10,
    'listopad': 11, 'listopada': 11,
    'grudzień': 12, 'grudnia': 12
}


def to_jpeg(content: bytes) -> bytes:
    """
    Converts any image Pillow can open (HEIC/HEIF, PNG, WEBP, ...) to JPEG bytes.
    JPEG input is returned unchanged.
    """
    try:
        img = Image.open(io.BytesIO(content))
        if img.format == 'JPEG':
            return content

        icc_profile = img.info.get('icc_profile') or b''

        # iPhones save images sideways and use EXIF to rotate them.
        # exif_transpose also drops the orientation tag, so the JPEG isn't rotated twice.
        img = ImageOps.exif_transpose(img)
        exif = img.getexif()
        if img.mode != 'RGB':
            img = img.convert('RGB')

        jpeg_buffer = io.BytesIO()
        img.save(jpeg_buffer, format='JPEG', quality=95, icc_profile=icc_profile, exif=exif)
        return jpeg_buffer.getvalue()

    except Exception as e:
        raise ValueError(f"Image conversion to JPEG failed: {e}") from e


def parse_polish_date(text: str) -> datetime.datetime:
    """
    Parses Polish date strings like 'poniedziałek, 16 lutego 2026 00:15'.
    Returns None if it can't be parsed.
    """
    if not text:
        return None

    cleaned = text.lower().replace(',', ' ')
    days = ['poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota', 'niedziela', 'poniedzialek', 'sroda', 'piatek']
    for day in days:
        cleaned = cleaned.replace(day, '')

    parts = cleaned.split()
    if len(parts) >= 4 and parts[1] in POLISH_MONTHS:
        try:
            hour, minute = map(int, parts[3].split(':'))
            return datetime.datetime(int(parts[2]), POLISH_MONTHS[parts[1]], int(parts[0]), hour, minute)
        except (ValueError, IndexError):
            pass

    return None
