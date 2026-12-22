import sys, os, json, re, secrets, hashlib, subprocess, shutil, threading, time, webbrowser, base64
from pathlib import Path
from datetime import datetime
from html import escape, unescape
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode, quote, unquote, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from validate_storage import validate_fragment

ROOT=Path(__file__).resolve().parent
DATA=Path(os.getenv('DESK_DATA',Path.home()/'.protocol-desk'))
DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
def read(p): return p.read_text(encoding='utf-8-sig')
def dump(o): return json.dumps(o,ensure_ascii=False)
def write(p,s):
    t=p.with_suffix(p.suffix+'.tmp')
    t.write_text(s,encoding='utf8')
    t.replace(p)
db=DATA/'state.json'
state=json.loads(read(db)) if db.exists() else dict(config=dict(projects=[],engine='diarize',model='llama',portal='https://ys.1bitai.ru'),jobs={})
jobs=state['jobs']
keys={k:os.getenv(k,'') for k in ('NEWTON_TOKEN','CONFLUENCE_TOKEN','GOOGLE_TOKEN')}
lock=threading.RLock()
pool=ThreadPoolExecutor(1)
def save():
    with lock: write(db,dump(state))
def change(j,**kw):
    with lock:
        j.update(kw)
        save()
def need(x,msg):
    if not x: raise ValueError(msg)
    return x
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a): return None
def api(url,headers,data=None,mime='application/json',raw=False,timeout=600):
    need(url.startswith('https://'),'Требуется HTTPS')
    if isinstance(data,dict): data=dump(data).encode()
    req=Request(url,data,{**headers,'Content-Type':mime})
    with build_opener(NoRedirect()).open(req,timeout=timeout) as response:
        b=response.read()
    return b if raw else json.loads(b)
def token(k): return need(keys[k],'Введите '+k+' в настройках')
def bearer(k): return {'Authorization':'Bearer '+token(k)}
engines={'diarize':'bit-asr-diarize3','v3':'bit-asr3','parakeet':'bit-transcribe-parakeet-prod','stereo-v3':'bit-dual-channel-v3'}
def service(c,key):
    domain=urlsplit(c['portal']).hostname
    need(domain and domain.startswith('ys.') and domain.endswith('.1bitai.ru'),'Укажите адрес https://ys.…')
    return 'https://'+key+'.'+domain[3:]
def poll(url,h,done):
    for _ in range(4800):
        time.sleep(3)
        r=api(url,h)
        if r['status']==done:return
        need(r['status'] not in ('ERROR','failed'),'Newton отклонил задачу. Проверьте формат и лимиты.')
    raise ValueError('Истекло время ожидания Newton')
def audio(j,c,folder):
    h={'token':token('NEWTON_TOKEN')}
    e=j.get('asr') or c['engine']
    base=service(c,engines[e])
    if not j.get('task'):
        src=folder/('input'+j['ext'])
        if j['ext'] not in ('.wav','.mp3','.ogg'):
            exe=ROOT/'ffmpeg.exe'
            ff=str(exe) if exe.exists() else need(shutil.which('ffmpeg'),'Запустите Start.cmd для подготовки FFmpeg')
            dest=folder/'audio.mp3'
            subprocess.run([ff,'-nostdin','-loglevel','error','-y','-i',str(src),'-vn','-ac','2' if e=='stereo-v3' else '1','-b:a','96k',str(dest)],check=True)
            src=dest
        boundary=secrets.token_hex(18)
        data=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{src.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()+src.read_bytes()+f'\r\n--{boundary}--\r\n'.encode())
        path='/start_dual_channel' if e=='stereo-v3' else '/start_transcribing'+('?diarize=true' if e=='diarize' else '')
        change(j,task=api(base+path,h,data,'multipart/form-data; boundary='+boundary)['task_id'],asr=e)
        del data
    q='?'+urlencode({'task_id':j['task']})
    poll(base+'/get_status'+q,h,'READY')
    b=api(base+('/get_json_result_v3' if e=='stereo-v3' else '/get_file')+q,h,raw=True)
    if e=='v3':return b.decode('utf-8-sig')
    obj=json.loads(b)
    rows=obj if isinstance(obj,list) else obj.get('segments',[])
    if not rows:return obj['text']
    return '\n'.join(f"{r.get('speaker','')} [{r.get('start',r.get('start_time',''))}]: {r['text']}" for r in rows)
def llm(c,prompt,text):
    base=service(c,'bit-summarize')+'/api/v1/tasks'
    h=bearer('NEWTON_TOKEN')
    tid=api(base,h,dict(text=text,model=c['model'],system_prompt=prompt))['task_id']
    url=base+'/'+quote(str(tid),safe='')
    poll(url+'/status',h,'completed')
    s=api(url+'/result',h)['summary'].strip()
    return json.loads(re.sub(r'^\x60{3}(?:json)?|\x60{3}$','',s).strip())
def wiki(c,path,data=None):
    need(c.get('wiki','').startswith('https://'),'Введите адрес Confluence с https://')
    h=bearer('CONFLUENCE_TOKEN')
    if c.get('email'):
        h={'Authorization':'Basic '+base64.b64encode((c['email']+':'+token('CONFLUENCE_TOKEN')).encode()).decode()}
    return api(c['wiki'].rstrip('/')+'/rest/api/content'+path,h,data)
def parent(s):
    return need(re.search(r'(?:^|pageId=|/pages/)(\d+)(?:$|[/?&#])',s),'Укажите ID страницы или URL с pageId').group(1)
def history(c,p):
    pages=[]
    start=0
    while True:
        r=wiki(c,'/'+parent(p['parent'])+'/child/page?expand=body.storage,version&limit=25&start='+str(start))
        for x in r['results']:
            if 'протокол' in x['title'].lower():
                pages.append((x['version']['when'],x['title'],x['body']['storage']['value']))
        if not r.get('_links',{}).get('next') or not r['results']:break
        start+=len(r['results'])
    return [title+' '+unescape(re.sub('<[^>]*>',' ',body))[:3200] for _,title,body in sorted(pages,reverse=True)[:5]]
def identify(c,s):
    found=[]
    for p in c['projects']:
        if any(x.strip() and re.search(r'(?<!\w)'+re.escape(x.strip())+r'(?!\w)',s,re.I) for x in (p['name']+','+p.get('aliases','')).split(',')):
            found.append(p['name'])
    return found[0] if len(found)==1 else ''
skill=ROOT/'skill'
repo=ROOT.parent/'portable-skills'/'meeting-protocol-storage'
if repo.exists():
    skill.mkdir(exist_ok=True)
    write(skill/'SKILL.md',read(repo/'SKILL.md'))
    write(skill/'template.xml',read(repo/'templates/protocol-template.xml'))
    write(skill/'rules.md','\n'.join(read(x) for x in sorted((repo/'references').glob('*.md'))))
prompt=read(skill/'SKILL.md')+read(skill/'rules.md')+read(skill/'template.xml')+"""
Transport override: return ONLY one JSON object. The application renders the nine sections to XML. All values in Russian, plain text. Unknown cells are empty strings. Do not assign attendees from history alone. Use exactly these keys and array widths, no column headers or numbering:
{"topic":"краткая тема 2–6 слов","client":"","meeting":"дата, время, место","people":[["сторона","роль","имя"]],"context":["цель","ситуация","проблема","результат"],"summary":["итог"],"blocks":[["блок","обсуждение","вывод","статус"]],"facts":[["процесс","состояние"]],"decisions":[["решение","обоснование"]],"issues":[["тип","вопрос","закрытие"]],"tasks":[["задача","результат","срок","ответственный"]]}
"""
def cell(s):
    need(isinstance(s,str),'Ожидался текст ячейки')
    return escape(s.strip()).replace('\n','<br />') or '<br />'
def render(o,j,link=''):
    parts=read(skill/'template.xml').strip().split('<h1>')[1:]
    def rows(i,k,w):
        lines=[]
        for n,r in enumerate(o[k],1):
            need(isinstance(r,list) and len(r)==w,'Неверная ширина '+k)
            if i in (4,6,7,8):r=[str(n)]+r
            lines.append('<tr>'+''.join('<td>'+cell(v)+'</td>' for v in r)+'</tr>')
        parts[i]=parts[i].replace('</tbody>',''.join(lines)+'</tbody>')
    src=''
    if j['ext']!='.txt' or j.get('record'):
        name=cell(j['name']) if j['ext']!='.txt' else 'Открыть запись'
        src='Запись: '+(f'<a href="{escape(j["record"])}">{name}</a>' if j.get('record') else name)+'<br />'
    txt=cell(j['file']+'.txt')
    src+='Расшифровка: '+(f'<a href="{escape(link)}">{txt}</a>' if link else txt)
    for i,values in [(0,[cell(o['client']),cell(j['project']+'. '+o['topic']),cell(o['meeting'] or j['date']),src]),(2,list(map(cell,o['context'])))]:
        need(len(values)==4,'Нужны 4 значения')
        parts[i]=re.sub('<br />',lambda _:values.pop(0),parts[i])
    need(o['summary'] and o['blocks'],'Пустой ответ модели')
    parts[3]=parts[3].replace('<ol></ol>','<ol>'+''.join('<li>'+cell(x)+'</li>' for x in o['summary'])+'</ol>')
    for params in [(1,'people',3),(4,'blocks',4),(5,'facts',2),(6,'decisions',2),(7,'issues',3),(8,'tasks',4)]:rows(*params)
    xml=''.join('<h1>'+x for x in parts)
    validate_fragment(xml)
    return xml
def archive(target,name,data):
    if not target.startswith('https://'):
        path=Path(target)
        need(target and path.is_absolute() and path.is_dir(),'Выберите существующую папку архива')
        out=path/name
        if out.exists():need(read(out)==data,'Файл уже существует и отличается')
        else:
            with out.open('x',encoding='utf8') as f:f.write(data)
        return ''
    folder=need(re.search(r'/folders/([\w-]+)',target),'Нужна ссылка на папку Google Drive').group(1)
    h=bearer('GOOGLE_TOKEN')
    q=urlencode(dict(q=f"'{folder}' in parents and name='{name}' and trashed=false",fields='files(id,md5Checksum)',supportsAllDrives='true',includeItemsFromAllDrives='true'))
    files=api('https://www.googleapis.com/drive/v3/files?'+q,h)['files']
    if files:
        need(files[0].get('md5Checksum')==hashlib.md5(data.encode()).hexdigest(),'В Drive есть другой файл с этим именем')
        fid=files[0]['id']
    else:
        meta=dump(dict(name=name,parents=[folder]))
        mime='application/xml' if name.endswith('.xml') else 'text/plain'
        body=f'--desk\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n--desk\r\nContent-Type: {mime}; charset=UTF-8\r\n\r\n{data}\r\n--desk--\r\n'
        fid=api('https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true',h,body.encode(),'multipart/related; boundary=desk')['id']
    return 'https://drive.google.com/file/d/'+fid+'/view'
def publish(j,p,c,d):
    need(j.get('date') and j.get('title'),'Укажите дату и сформируйте протокол')
    pid=parent(p['parent'])
    info=wiki(c,'/'+pid+'?expand=space')
    space=info['space']['key']
    matches=wiki(c,'?'+urlencode(dict(spaceKey=space,title=j['title'],expand='ancestors,body.storage')))['results']
    need(not matches,'Страница с таким названием уже есть. Проверьте Confluence.')
    link=archive(p['drive'],j['file']+'.txt',read(d/'text.txt'))
    xml=render(json.loads(read(d/'result.json')),j,link)
    write(d/'protocol.xml',xml)
    archive(p['drive'],j['file']+'.xml',xml)
    page=wiki(c,'',dict(type='page',title=j['title'],space=dict(key=space),ancestors=[dict(id=pid)],body=dict(storage=dict(value=xml,representation='storage'))))
    change(j,page=str(page['id']),status='Опубликовано')
def run(j,c,action):
    d=DATA/j['id']
    try:
        if not (d/'text.txt').exists():
            change(j,status='Расшифровка')
            txt=read(d/'input.txt') if j['ext']=='.txt' else audio(j,c,d)
            write(d/'text.txt',need(txt.strip(),'Пустая расшифровка'))
            (d/('input'+j['ext'])).unlink(missing_ok=True)
            (d/'audio.mp3').unlink(missing_ok=True)
        s=read(d/'text.txt')
        if not j.get('project'):
            name=identify(c,j['name']+' '+s)
            if not name:
                change(j,status='Выберите проект')
                return
            change(j,project=name)
        p=need(next((x for x in c['projects'] if x['name']==j['project']),None),'Проект отсутствует в настройках')
        route=[c.get('wiki'),p]
        if action=='publish':
            need(route==j.get('route'),'Изменились настройки. Сформируйте заново.')
            publish(j,p,c,d)
            return
        change(j,status='Подготовка протокола',title='',route=route)
        prev=history(c,p) if p.get('parent') else []
        o=llm(c,prompt,dump(dict(project=p['name'],date=j['date'],filename=j['name'],previous=prev,transcript=s)))
        topic=need(o['topic'].strip(),'Нет темы')
        date=datetime.fromisoformat(j['date']).strftime('%d.%m.%Y') if j['date'] else ''
        title=('Протокол от '+date if date else 'Протокол')+'. '+topic
        stem=re.sub(r'[^\w.-]+','_',title)[:100]+'_'+j['id'][:8]
        change(j,file=stem,previous=len(prev))
        write(d/'result.json',dump(o))
        write(d/'protocol.xml',render(o,j))
        change(j,title=title,status='Черновик')
        if c.get('auto') and action=='new' and date and p.get('parent') and p.get('drive'):
            publish(j,p,c,d)
    except Exception as e:
        change(j,status='Ошибка',error=str(e)[:350])
    finally:change(j,busy=False)
def start(j,action,params):
    with lock:
        need(not j.get('busy') and not j.get('page'),'Задача занята или опубликована')
        if action=='draft':
            change(j,project=params['project'],date=params['date'],title='')
        change(j,busy=True,error='',status='В очереди')
        pool.submit(run,j,state['config'],action)
def ingest(stream,size,name,date='',project='',record=''):
    ext=Path(name).suffix.lower()
    need(ext in extensions or ext=='.txt','Формат не поддерживается')
    need(not record or record.startswith('https://'),'Ссылка должна начинаться с https://')
    if not date:
        m=re.search(r'\b(\d{2}\.\d{2}\.\d{2,4}|\d{4}-\d{2}-\d{2})\b',name)
        if m:
            for fmt in ('%d.%m.%Y','%d.%m.%y','%Y-%m-%d'):
                try:date=datetime.strptime(m[1],fmt).date().isoformat()
                except ValueError:pass
    import tempfile
    h=hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=DATA,delete=False) as t:
        while size:
            b=need(stream.read(min(size,1048576)),'Неполный файл')
            t.write(b);h.update(b);size-=len(b)
    key=h.hexdigest()
    with lock:
        if key in jobs:
            Path(t.name).unlink()
            return 'Запись уже в списке'
        d=DATA/key
        d.mkdir(exist_ok=True)
        Path(t.name).replace(d/('input'+ext))
        jobs[key]=dict(id=key,name=name,ext=ext,date=date,project=project,record=record)
        start(jobs[key],'new',{})
    return 'Добавлено в очередь'
extensions={'.mp4','.mov','.mkv','.webm','.avi','.wav','.mp3','.m4a','.ogg'}
def watch():
    seen={}
    while True:
        time.sleep(60)
        c=state['config']
        if not c.get('watch') or not keys['NEWTON_TOKEN']:continue
        for line in c.get('folders','').splitlines():
            if not line.strip():continue
            try:
                for f in Path(line.strip()).iterdir():
                    if f.suffix.lower() not in extensions or not f.is_file() or f.is_symlink():continue
                    st=f.stat()
                    sig=(st.st_mtime_ns,st.st_size)
                    if not st.st_size or seen.get(f)==(sig,True):continue
                    if seen.get(f)!=(sig,False):
                        seen[f]=(sig,False)
                        continue
                    with f.open('rb') as stream:ingest(stream,st.st_size,f.name)
                    seen[f]=(sig,True)
            except Exception as e:print('Папка:',e)
from windows_tools import protect,choose_folders
from urllib.error import HTTPError,URLError
startup_warning=''
if os.name=='nt' and state.get('vault'):
    try:
        for k,v in json.loads(protect(base64.b64decode(state['vault']),True)).items():
            if k in keys and not keys[k]: keys[k]=v
    except Exception:
        startup_warning='Windows не смогла прочитать токены. Введите их заново.'

def credentials(x):
    result=keys.copy()
    for k in result:
        if x.get(k):
            v=x[k].strip()
            v=re.sub(r'^(?:export\s+)?'+k+r'\s*=\s*','',v).strip('"\'')
            result[k]=re.sub('^Bearer +','',v,flags=re.I)
    return result

def persist(x):
    global startup_warning
    cfg=x['config']
    names=[p['name'].strip().casefold() for p in cfg['projects']]
    need(all(names) and len(names)==len(set(names)),'Укажите уникальные названия проектов')
    with lock:
        updated=credentials(x)
        saved=dict(state,config=cfg)
        saved.pop('vault',None)
        if cfg.get('remember'):
            need(os.name=='nt','Сохранение токенов поддерживается только в Windows')
            saved['vault']=base64.b64encode(protect(dump(updated).encode())).decode()
        write(db,dump(saved))
        state.clear()
        state.update(saved)
        keys.update(updated)
        startup_warning=''

def diagnose(x):
    cfg=x['config']
    creds=credentials(x)
    service_name=x['kind']
    def get(url,h):
        try:return api(url,h,timeout=15)
        except HTTPError as e:
            reason={401:'проверьте токен и тип входа',403:'недостаточно прав',404:'проверьте адрес и ID',429:'лимит запросов'}.get(e.code,'ошибка сервиса')
            raise ValueError(f'HTTP {e.code} · {reason}') from None
        except URLError as e:raise ValueError('Проверьте сеть, VPN и сертификат. '+str(e.reason)) from None
        except json.JSONDecodeError:raise ValueError('Сервис вернул не JSON. Проверьте адрес API и вход через SSO.') from None
    if service_name=='Newton':
        t=need(creds['NEWTON_TOKEN'],'Введите токен Newton')
        me=get(service(cfg,'bit-auth')+'/me',{'token':t})
        need(me.get('email'),'Не удалось подтвердить учётную запись Newton')
        return 'Newton · авторизация подтверждена'
    if service_name=='Confluence':
        url=cfg['wiki'].rstrip('/')
        need(url.startswith('https://'),'Введите адрес Confluence с https://')
        t=need(creds['CONFLUENCE_TOKEN'],'Введите токен Confluence')
        h={'Authorization':'Bearer '+t}
        if cfg.get('email'):h={'Authorization':'Basic '+base64.b64encode((cfg['email']+':'+t).encode()).decode()}
        me=get(url+'/rest/api/user/current',h)
        need(me.get('type')!='anonymous' and (me.get('username') or me.get('accountId') or me.get('userKey')),'Не подтверждён вход в Confluence')
        titles=[]
        for p in cfg['projects']:
            if p['parent']:titles.append(get(url+'/rest/api/content/'+parent(p['parent']),h)['title'])
        return 'Confluence · вход выполнен'+(' · доступны страницы '+', '.join(titles) if titles else '')
    if service_name=='Drive':
        folders=[p['drive'] for p in cfg['projects'] if p.get('drive')]
        local=[f for f in folders if not f.startswith('https://')]
        for f in local:
            need(Path(f).is_absolute() and Path(f).is_dir() and os.access(f,os.W_OK),'Нет доступа к папке '+f)
        remote=[f for f in folders if f not in local]
        if not remote and local:return 'Локальные архивы доступны · синхронизацию проверяет клиент Drive'
        h={'Authorization':'Bearer '+need(creds['GOOGLE_TOKEN'],'Введите токен Google или путь к локальному архиву')}
        get('https://www.googleapis.com/drive/v3/about?fields=user',h)
        for link in remote:
            fid=need(re.search(r'/folders/([\w-]+)',link),'Нужна ссылка на папку Drive').group(1)
            meta=get('https://www.googleapis.com/drive/v3/files/'+fid+'?supportsAllDrives=true&fields=mimeType,capabilities(canAddChildren)',h)
            need(meta['mimeType']=='application/vnd.google-apps.folder' and meta['capabilities']['canAddChildren'],'В папку нельзя добавлять файлы')
        return 'Google Drive · вход выполнен, проверено папок '+str(len(folders))
    raise ValueError('Неизвестный сервис')

nonce=secrets.token_urlsafe(32)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,b,mime='application/json',code=200):
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Length',str(len(b)))
        self.end_headers();self.wfile.write(b)
    def do_GET(self):
        if self.path=='/favicon.ico':return self.send(b'','image/x-icon',204)
        if self.headers.get('Host')!=host or self.path!='/':return self.send_error(404)
        self.send(read(ROOT/'index.html').replace('NONCE_KEY',nonce).encode(),'text/html')
    def do_POST(self):
        if self.headers.get('Host')!=host or self.headers.get('X-Desk')!=nonce:return self.send_error(403)
        try:
            n=int(self.headers['Content-Length'])
            if self.path=='/upload':
                msg=ingest(self.rfile,n,*json.loads(unquote(self.headers['X-Info'])))
            else:
                x=json.loads(self.rfile.read(n))
                msg='Готово'
                if self.path=='/state':
                    with lock:return self.send(dump(dict(warning=startup_warning,windows=os.name=='nt',config=state['config'],jobs=list(jobs.values())[::-1],keys=[k for k in keys if keys[k]])).encode())
                if self.path=='/save':
                    persist(x)
                elif self.path=='/check':msg=diagnose(x)
                elif self.path=='/folders':
                    need(os.name=='nt','Проводник доступен в Windows. Вставьте пути вручную.')
                    msg=choose_folders()
                elif self.path=='/quit':
                    need(not any(j.get('busy') for j in jobs.values()),'Дождитесь окончания обработки')
                    self.send(dump(msg).encode())
                    self.wfile.flush()
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return
                elif self.path=='/parent':
                    msg=wiki(x['config'],'/'+parent(x['parent']))['title']
                else:
                    j=jobs[x['id']]
                    if self.path in ('/text','/xml'):
                        f='text.txt' if self.path=='/text' else 'protocol.xml'
                        return self.send(read(DATA/j['id']/f).encode(),'text/plain')
                    need(self.path in ('/draft','/publish'),'Команда недоступна')
                    start(j,self.path[1:],x)
            self.send(dump(msg).encode())
        except Exception as e:self.send(dump(str(e)).encode(),code=400)
if __name__=='__main__':
    for j in jobs.values():
        if j.get('busy'):change(j,busy=False,status='Прервано')
    try:server=ThreadingHTTPServer(('127.0.0.1',17861),Handler)
    except OSError as err:
        if err.errno not in (98,10048,48):raise
        webbrowser.open('http://127.0.0.1:17861/')
        sys.exit(0)
    host='127.0.0.1:17861'
    threading.Thread(target=watch,daemon=True).start()
    print('http://'+host)
    webbrowser.open('http://'+host)
    server.serve_forever()
