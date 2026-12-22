"""Google OAuth for a desktop application. Credentials stay on this machine."""
import base64, hashlib, json, os, re, secrets, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError

ABOUT='https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)'
SCOPE='https://www.googleapis.com/auth/drive'
TOKEN='https://oauth2.googleapis.com/token'

class DriveLogin:
    def __init__(self,path,protect,api):
        self.path,self.protect,self.api=path,protect,api
        self.lock=threading.RLock()
        self.pending=None
        self.session={}
        self.message=''
        self.access=''
        self.expiry=0
        self.persistent=False
        if path.exists():
            try:
                self.session=json.loads(protect(path.read_bytes(),True))
                self.persistent=True
            except Exception:
                self.message='Windows не смогла прочитать авторизацию Google. Войдите заново.'

    def info(self):
        return dict(account=self.session.get('account',''),pending=bool(self.pending),
                    message=self.message,persistent=self.persistent)

    def store(self,data,remember):
        if remember:
            enc=self.protect(json.dumps(data).encode())
            tmp=self.path.with_suffix('.tmp')
            tmp.write_bytes(enc)
            tmp.replace(self.path)
        else:
            self.path.unlink(missing_ok=True)
        self.session=data
        self.persistent=remember

    def forget(self):
        with self.lock:
            self.pending=None
            self.store({},False)
            self.access=''
            self.expiry=0
            self.message='Вход Google удалён с этого компьютера.'

    def exchange(self,fields):
        try:
            return self.api(TOKEN,{},urlencode(fields).encode(),'application/x-www-form-urlencoded',timeout=30)
        except HTTPError as exc:
            try:err=json.loads(exc.read()).get('error')
            except Exception:err=None
            if err=='invalid_grant':
                raise ValueError('Google отклонил разрешение. Нажмите «Войти через Google» заново.') from None
            if err=='invalid_client':
                raise ValueError('Проверьте JSON клиента Google типа Desktop app.') from None
            raise ValueError('Google OAuth · HTTP '+str(exc.code)) from None

    def begin(self,client,remember):
        if remember and os.name!='nt':raise ValueError('Постоянный вход доступен в Windows.')
        cfg=client.get('installed',{}) if isinstance(client,dict) else {}
        cid=cfg.get('client_id','')
        secret=cfg.get('client_secret','')
        if not re.fullmatch(r'[A-Za-z0-9._-]+\.apps\.googleusercontent\.com',cid) or not secret:
            raise ValueError('Выберите JSON OAuth-клиента типа Desktop app из Google Cloud.')
        state=secrets.token_urlsafe(32)
        verifier=secrets.token_urlsafe(64)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        login=self
        class Callback(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                parts=urlsplit(self.path)
                args=parse_qs(parts.query)
                v=args.get('state',[''])[0]
                if (self.headers.get('Host')!=address or parts.path!='/' or
                    not secrets.compare_digest(v.encode(),state.encode())):
                    return self.send_error(403)
                with login.lock:
                    if login.pending!=state or time.monotonic()>deadline:return self.send_error(410)
                    try:
                        if not args.get('code'):raise ValueError('Вход в Google отменён.')
                        auth=dict(client_id=cid,client_secret=secret)
                        result=login.exchange(dict(auth,grant_type='authorization_code',
                            code=args['code'][0],redirect_uri=redirect,code_verifier=verifier))
                        if not result.get('refresh_token'):
                            raise ValueError('Google не выдал разрешение на обновление. Повторите вход с подтверждением доступа.')
                        access=result['access_token']
                        user=login.api(ABOUT,{'Authorization':'Bearer '+access},timeout=20)['user']
                        account=user.get('emailAddress') or user.get('displayName')
                        if not account:raise ValueError('Не удалось определить аккаунт Google.')
                        login.store(dict(auth,refresh_token=result['refresh_token'],account=account),remember)
                        login.access=access
                        login.expiry=time.time()+int(result['expires_in'])
                        login.message='Google Drive подключён. Вернитесь в Protocol Desk.'
                    except HTTPError as exc:
                        login.message=f'Google Drive · HTTP {exc.code}. Проверьте включение Drive API и разрешения.'
                    except ValueError as exc:login.message=str(exc)[:240]
                    except Exception:login.message='Не удалось завершить вход. Проверьте сеть и доступ к профилю Windows.'
                    finally:login.pending=None
                    msg=login.message.encode()
                self.send_response(200)
                self.send_header('Content-Type','text/plain; charset=utf-8')
                self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer')
                self.end_headers()
                self.wfile.write(msg)
        server=ThreadingHTTPServer(('127.0.0.1',0),Callback)
        server.timeout=0.5
        address='127.0.0.1:'+str(server.server_port)
        redirect='http://'+address
        deadline=time.monotonic()+300
        with self.lock:
            self.pending=state
            self.message='Завершите вход в течение пяти минут.'
        def listen():
            with server:
                while self.pending==state and time.monotonic()<deadline:server.handle_request()
            with self.lock:
                if self.pending==state:
                    self.pending=None
                    self.message='Время входа истекло. Начните заново.'
        threading.Thread(target=listen,daemon=True).start()
        return 'https://accounts.google.com/o/oauth2/v2/auth?'+urlencode(dict(
            client_id=cid,response_type='code',redirect_uri=redirect,scope=SCOPE,
            access_type='offline',prompt='consent select_account',state=state,
            code_challenge_method='S256',code_challenge=challenge))

    def get_access(self):
        if self.access and self.expiry>time.time()+90:return self.access
        fields={k:self.session[k] for k in ('client_id','client_secret','refresh_token')}
        result=self.exchange(dict(fields,grant_type='refresh_token'))
        if result.get('refresh_token'):
            self.store(dict(self.session,refresh_token=result['refresh_token']),self.persistent)
        self.access=result['access_token']
        self.expiry=time.time()+int(result['expires_in'])
        return self.access

    def request(self,url,manual='',data=None,mime='application/json',timeout=60):
        if not url.startswith('https://www.googleapis.com/'):raise ValueError('Требуется Google Drive API')
        with self.lock:
            for attempt in range(2):
                key=self.get_access() if self.session else manual
                if not key:raise ValueError('Войдите через Google в настройках архива.')
                try:
                    return self.api(url,{'Authorization':'Bearer '+key},data,mime,timeout=timeout)
                except HTTPError as exc:
                    if exc.code==401 and self.session and attempt==0:
                        self.access=''
                        continue
                    if exc.code==401:raise ValueError('Google Drive · HTTP 401. Войдите через Google заново. Временный токен не продлевается.') from None
                    if exc.code==403:raise ValueError('Google Drive · HTTP 403. Проверьте права на папку, лимиты и включение Drive API.') from None
                    if exc.code==404:raise ValueError('Google Drive не нашёл папку. Проверьте ссылку и выбранный аккаунт.') from None
                    raise
