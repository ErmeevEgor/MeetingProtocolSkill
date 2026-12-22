"""Google Drive requests using only the access token provided by the user."""
from urllib.error import HTTPError

ABOUT='https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)'

class DriveToken:
    def __init__(self,api):
        self.api=api

    def request(self,url,manual='',data=None,mime='application/json',timeout=60):
        if not url.startswith('https://www.googleapis.com/'):
            raise ValueError('Требуется Google Drive API')
        if not manual:
            raise ValueError('Введите Google Access Token или выберите локальную папку для этого проекта.')
        try:
            return self.api(url,{'Authorization':'Bearer '+manual},data,mime,timeout=timeout)
        except HTTPError as exc:
            if exc.code==401:
                raise ValueError('Google Drive · HTTP 401. Токен отклонён. Укажите новый Access Token или переключите проект на локальную папку.') from None
            if exc.code==403:
                raise ValueError('Google Drive · HTTP 403. Проверьте разрешения токена и права на папку.') from None
            if exc.code==404:
                raise ValueError('Google Drive не нашёл папку. Проверьте ссылку и доступ.') from None
            raise
