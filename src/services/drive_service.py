import io
import google.auth
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from config import GOOGLE_DRIVE_FOLDER_ID

class DriveService:
    def __init__(self):
        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/drive.readonly'])
        self._service = build('drive', 'v3', credentials=credentials)

    def list_images(self) -> list:
        """Lists non-trashed images in the folder, including HEIC uploaded without an image mime type."""
        files, token = [], None
        while True:
            results = self._service.files().list(
                q=f"'{GOOGLE_DRIVE_FOLDER_ID}' in parents and trashed = false and (mimeType contains 'image/' or mimeType='image/heic' or name contains '.heic')",
                fields="nextPageToken, files(id, name, mimeType, md5Checksum)",
                pageSize=1000,
                pageToken=token
            ).execute()
            files += results.get('files', [])
            token = results.get('nextPageToken')
            if not token:
                return files

    def download_file(self, file_id: str) -> bytes:
        request = self._service.files().get_media(fileId=file_id)
        file_content = io.BytesIO()
        downloader = MediaIoBaseDownload(file_content, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return file_content.getvalue()
