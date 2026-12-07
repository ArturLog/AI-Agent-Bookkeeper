from google.cloud import storage
from config import UPLOADS_BUCKET

UPLOADS_PREFIX = 'bookkeeper'


class UploadsService:
    """Photos uploaded on the portfolio's /books page, stored as bookkeeper/{YYYY-MM}/{timestamp}-{id}-{name}."""
    def __init__(self):
        self._client = storage.Client()
        self._bucket = self._client.bucket(UPLOADS_BUCKET)

    def list_images(self, month: str) -> list:
        """Lists the photos uploaded for month (YYYY-MM); the upload prefix in the name keeps same-named photos apart."""
        blobs = self._client.list_blobs(self._bucket, prefix=f"{UPLOADS_PREFIX}/{month}/")
        return [{'id': blob.name, 'name': blob.name.rsplit('/', 1)[-1], 'md5Checksum': blob.md5_hash} for blob in blobs]

    def download_file(self, file_id: str) -> bytes:
        return self._bucket.blob(file_id).download_as_bytes()
