import google.auth
from googleapiclient.discovery import build

class SheetsService:
    def __init__(self, spreadsheet_id):
        self.spreadsheet_id = spreadsheet_id
        credentials, _ = google.auth.default(
            scopes=['https://www.googleapis.com/auth/spreadsheets']
        )
        self._service = build('sheets', 'v4', credentials=credentials)

    def update_monthly_sheet(self, sheet_name, reports, hours_data):
        """
        Creates or overwrites the month tab.
        Columns: Day, Tips, Netto 23%, Netto 8%, Total Netto, <one column per employee>
        """
        spreadsheet = self._service.spreadsheets().get(spreadsheetId=self.spreadsheet_id).execute()
        sheet_id = next((s['properties']['sheetId'] for s in spreadsheet.get('sheets', [])
                         if s['properties']['title'] == sheet_name), None)

        if sheet_id is not None:
            self._service.spreadsheets().values().clear(
                spreadsheetId=self.spreadsheet_id,
                range=sheet_name
            ).execute()
        else:
            body = {
                'requests': [{
                    'addSheet': {
                        'properties': {'title': sheet_name}
                    }
                }]
            }
            res = self._service.spreadsheets().batchUpdate(
                spreadsheetId=self.spreadsheet_id,
                body=body
            ).execute()
            sheet_id = res['replies'][0]['addSheet']['properties']['sheetId']

        # A second photo of the same employee's sheet must not double the hours
        hours = {}
        for entry in hours_data:
            for shift in entry['data']:
                key = (entry['name'], shift['day'])
                hours[key] = max(hours.get(key, 0.0), shift['hours_decimal'])
        employees = sorted(set(h['name'] for h in hours_data))

        rows = [["Day", "Tips", "Netto 23%", "Netto 8%", "Total Netto"] + employees]
        for day in range(1, 32):
            # The same report photographed twice is counted once; the printed time identifies it better than date_str
            day_reports = {(r['date'], r['netto_sum']): r for r in reports if r['date'].day == day}.values()
            row = [day] + [round(sum(r[k] for r in day_reports), 2) for k in ('tips', 'netto_23', 'netto_8', 'netto_sum')]
            row += [hours.get((name, day)) or "" for name in employees]   # no hours -> blank cell, not 0
            if any(row[1:]):
                rows.append(row)

        body = {'values': rows}
        self._service.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"{sheet_name}!A1",
            valueInputOption="RAW",
            body=body
        ).execute()

        format_body = {
            'requests': [{
                'repeatCell': {
                    'range': {
                        'sheetId': sheet_id,
                        'startRowIndex': 0,
                        'endRowIndex': 1
                    },
                    'cell': {
                        'userEnteredFormat': {
                            'textFormat': {'bold': True},
                            'backgroundColor': {'red': 0.9, 'green': 0.9, 'blue': 0.9}
                        }
                    },
                    'fields': 'userEnteredFormat(textFormat,backgroundColor)'
                }
            }]
        }
        self._service.spreadsheets().batchUpdate(
            spreadsheetId=self.spreadsheet_id,
            body=format_body
        ).execute()

        print(f"Successfully updated sheet: {sheet_name}")
