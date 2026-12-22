import os,tempfile,io,time,unittest
from unittest.mock import patch
from pathlib import Path
sandbox=tempfile.TemporaryDirectory()
os.environ['DESK_DATA']=sandbox.name
import app

class Flow(unittest.TestCase):
    def test_pipeline(self):
        p=dict(name='Тест',aliases='Север',parent='https://example.org/pages/viewpage.action?pageId=123',drive=sandbox.name)
        c=app.state['config']
        c.update(projects=[p,dict(name='Юг')],wiki='https://example.org',auto=True)
        self.assertEqual(app.identify(c,'Север и Юг'),'')
        self.assertEqual(app.identify(c,'неизвестный'),'')
        self.assertEqual(app.identify(c,'Север'),'Тест')
        reply=dict(client='ООО <Тест>',topic='Отбор по заказам',meeting='',people=[],context=['цель','','',''],summary=['тест'],blocks=[['a','b','c','d']],facts=[],decisions=[],issues=[],tasks=[['задача','','','']])
        calls=[]
        def wiki(c,path,data=None):
            calls.append((path,data))
            if data:return dict(id='456')
            if 'expand=ancestors' in path and path.startswith('/456?'):return dict(title='Протокол от 22.12.2026. Отбор по заказам',ancestors=[dict(id='123')])
            if 'child/attachment' in path:return dict(results=[dict(title=app.attachment_name(next(iter(app.jobs.values()))))])
            if 'expand=space' in path:return dict(space={'key':'TEST'})
            if 'child/page' in path:return dict(results=[dict(title='Протокол 1',version=dict(when='2026'),body=dict(storage=dict(value='Клиент')))])
            return dict(results=[])
        with patch.object(app,'wiki',wiki),patch.object(app,'llm',side_effect=[dict(id=1,confidence='high',evidence='Север',reason='Клиент'),reply,dict(fills=[])]) as llm:
            b='Встреча Север'.encode()
            app.ingest(io.BytesIO(b),len(b),'тест 22.12.26.txt')
            app.pool.submit(lambda:None).result(timeout=5)
            j=next(iter(app.jobs.values()))
            self.assertEqual(j['status'],'Опубликовано',j)
            self.assertIn('Клиент',llm.call_args.args[-1])
            page=next(data for path,data in calls if data)
            self.assertEqual(page['ancestors'],[dict(id='123')])
            self.assertEqual(page['title'],'Протокол от 22.12.2026. Отбор по заказам')
            xml=page['body']['storage']['value']
            self.assertEqual(xml.count('<h1>'),9)
            self.assertIn('&lt;Тест&gt;',xml)
            self.assertTrue(list(Path(sandbox.name).glob('*.txt')))
            self.assertTrue(list(Path(sandbox.name).glob('*.xml')))
            self.assertIn('уже',app.ingest(io.BytesIO(b),len(b),'дубль.txt'))
    def test_audio(self):
        d=Path(sandbox.name)
        (d/'input.wav').write_bytes(b'test')
        with patch.dict(app.keys,NEWTON_TOKEN='fake'), patch.object(app,'poll'), patch.object(app,'api',side_effect=[dict(task_id='1'),b'[{"speaker":"A","start":1,"text":"OK"}]']):
            self.assertIn('A [1]: OK',app.audio(dict(ext='.wav'),app.state['config'],d))
    def test_drive(self):
        with patch.dict(app.keys,GOOGLE_TOKEN='fake'), patch.object(app,'api',side_effect=[dict(files=[]),dict(id='abc')]):
            self.assertIn('/abc/view',app.archive('https://drive.google.com/drive/folders/123','test.txt','text'))

class Settings(unittest.TestCase):
    def test_connections(self):
        params=dict(config=dict(portal='https://ys.1bitai.ru/',wiki='https://wiki.example.org',projects=[]),
                    NEWTON_TOKEN='export NEWTON_TOKEN=test',CONFLUENCE_TOKEN='fake')
        with patch.object(app,'api',return_value={'email':'example','username':'test'}) as get:
            self.assertIn('Newton',app.diagnose(dict(params,kind='Newton')))
            get.assert_called_with('https://bit-auth.1bitai.ru/me',{'token':'test'},timeout=15)
            self.assertIn('Confluence',app.diagnose(dict(params,kind='Confluence')))
    def test_no_loss_on_failed_save(self):
        old=app.state['config']
        with patch.object(app,'write',side_effect=OSError('denied')):
            with self.assertRaises(OSError):
                app.persist(dict(config=dict(projects=[])))
        self.assertIs(app.state['config'],old)
    def test_windows_only(self):
        if os.name!='nt':self.skipTest('Windows DPAPI')
        self.assertEqual(app.protect(app.protect(b'example'),True),b'example')

class Recovery(unittest.TestCase):
    def test_dates(self):
        for name in ['Встреча в Телемосте 22.12.26 14-03-27 — запись.webm','video_2026-12-22_14.mp4','Встреча_22_12_2026.mov']:
            self.assertEqual(app.detect_date(name),'2026-12-22')
        self.assertFalse(app.detect_date('31.02.26.mp4'))
    def test_resume(self):
        reply=dict(client='Тест',topic='Тест протокола',meeting='',people=[],context=['цель','','',''],summary=['итог'],blocks=[['a','b','c','d']],facts=[],decisions=[],issues=[],tasks=[])
        d=app.DATA/'reuse'
        d.mkdir(exist_ok=True)
        app.write(d/'text.txt','готовый текст')
        j=dict(id='reuse',project='A',date='2026-12-22',name='a.webm',ext='.webm')
        with patch.object(app,'audio') as audio,patch.object(app,'llm',side_effect=['','Ответ модели: '+app.dump(reply),dict(fills=[])]) as gen:
            app.run(j,dict(projects=[dict(name='A')],model='llama'),'draft')
            self.assertEqual(j['status'],'Черновик',j)
            self.assertEqual(gen.call_count,3)
            audio.assert_not_called()
            self.assertTrue(j['hasText'])

class Removal(unittest.TestCase):
    def test_reupload(self):
        b=b'fresh recording'
        key=app.hashlib.sha256(b).hexdigest()
        with patch.object(app,'start') as start:
            app.ingest(io.BytesIO(b),len(b),'video.webm')
            d=app.DATA/key
            app.write(d/'text.txt','old')
            app.jobs[key]['busy']=True
            with self.assertRaises(ValueError):app.remove_job(key)
            app.jobs[key]['busy']=False
            with patch.object(app,'save',side_effect=OSError()):
                with self.assertRaises(OSError):app.remove_job(key)
            self.assertTrue((d/'text.txt').exists())
            app.remove_job(key)
            self.assertFalse(d.exists())
            app.ingest(io.BytesIO(b),len(b),'video.webm',watched=True)
            self.assertNotIn(key,app.jobs)
            app.ingest(io.BytesIO(b),len(b),'video.webm')
            self.assertFalse((d/'text.txt').exists())
            self.assertEqual(start.call_count,2)
            app.remove_job(key)

class Automation(unittest.TestCase):
    def test_calendar(self):
        from datetime import date
        day=date(2026,12,22)
        f=Path('Встреча 21.12.26 18-55-22.webm')
        self.assertFalse(app.recent(f,None,1,day))
        self.assertTrue(app.recent(f,None,2,day))
        self.assertTrue(app.recent(Path('22.12.26.mp4'),None,1,day))
        self.assertFalse(app.recent(Path('23.12.26.mp4'),None,2,day))
    def test_same_recording(self):
        with tempfile.TemporaryDirectory() as root:
            import datetime
            f=Path(root)/(datetime.date.today().strftime('%d.%m.%Y')+'.webm')
            f.write_bytes(b'watched-video')
            os.utime(f,(time.time()-50,)*2)
            cfg=dict(folders=root,days=1)
            with patch.object(app,'start') as start,patch.object(app,'wake') as event:
                event.wait.return_value=event.is_set.return_value=False
                seen={}
                app.scan(cfg,seen)
                app.scan(cfg,seen)
                app.scan(cfg,{})
                self.assertEqual(start.call_count,1)
                app.remove_job(app.hashlib.sha256(f.read_bytes()).hexdigest())
                app.scan(cfg,{})
                self.assertEqual(start.call_count,1)
    def test_fallback(self):
        d=app.DATA/'fallback'
        d.mkdir(exist_ok=True)
        app.write(d/'text.txt','Внутренняя планёрка')
        j=dict(id='fallback',date='2026-12-22',name='a.webm',ext='.webm')
        reply=dict(client='',topic='План работы',meeting='',people=[],context=['цель','','',''],summary=['итог'],blocks=[['a','b','c','d']],facts=[],decisions=[],issues=[],tasks=[])
        cfg=dict(projects=[],model='llama',auto=True,otherParent='919',wiki='https://example.org')
        with patch.object(app,'llm',side_effect=[reply,dict(fills=[])]),patch.object(app,'history') as history,patch.object(app,'wiki',side_effect=[{'space':{'key':'A'}},{'results':[]},{'id':'10'},dict(title='Протокол от 22.12.2026. План работы',ancestors=[dict(id='919')]),{'results':[]}]) as wiki,patch.object(app,'wiki_headers',return_value={}),patch.object(app,'api',return_value={'results':[{'title':'transcript-fallback.txt'}]}) as upload:
            app.run(j,cfg,'new')
            self.assertEqual(j['status'],'Опубликовано',j)
            self.assertTrue(j['attached'])
            self.assertIn('Внутренняя планёрка'.encode(),upload.call_args.args[2])
            self.assertEqual(wiki.call_args_list[2].args[-1]['ancestors'],[{'id':'919'}])
            history.assert_not_called()

class Recognition(unittest.TestCase):
    def test_automatic(self):
        c=dict(model='llama',projects=[dict(name='РоялФуд',aliases='ДиМакс, 3PL, приёмка по SSCC')])
        j=dict(name='meeting.webm')
        raw=dict(id=1,confidence='high',evidence='паллеты по SSCC',reason='Склад',participants=[dict(name='Наталья',quote='Наталья, как принимаем')])
        s='Наталья, как принимаем паллеты по SSCC?'
        with patch.object(app,'llm',return_value=raw):
            self.assertEqual(app.classify(j,c,s),'РоялФуд')
            o=dict(people=[['','','Спикер 05'],['','','Speaker_03'],['','','УЧАСТНИК_7']])
            app.clean_people(o,j,s,[])
            self.assertEqual(o['people'],[['','','Наталья']])
            raw['confidence']='low'
            self.assertEqual(app.classify(j,c,s),'')
            raw['confidence']='high'
            raw['evidence']='Вымышленная цитата'
            self.assertEqual(app.classify(j,c,s),'')
    def test_existing(self):
        d=app.DATA/'old'
        d.mkdir(exist_ok=True)
        app.write(d/'text.txt','Пример')
        j=dict(id='old',title='Тема',route=['https://wiki.example.org',dict(parent='9')],page='12')
        with patch.object(app,'wiki',side_effect=[dict(title='Тема',ancestors=[dict(id='9')]),dict(results=[dict(title='transcript-old.txt')])]),patch.object(app,'llm') as llm:
            app.run(j,dict(wiki='https://wiki.example.org'),'attach')
            self.assertTrue(j['attached'])
            llm.assert_not_called()

class BitAI(unittest.TestCase):
    def test_catalog(self):
        with patch.object(app,'api',return_value={'data':[{'id':'y'},{'id':'x'},{'id':'y'}]}) as request:
            self.assertEqual(app.bit_models('abc'),['x','y'])
            self.assertEqual(request.call_args.args[0],'https://api.1bitai.ru/v1/models')
    def test_isolated_credentials(self):
        c=dict(provider='bit',bitModel='example-model',model='llama')
        with patch.dict(app.keys,BITAI_TOKEN='office',NEWTON_TOKEN='speech'),patch.object(app,'api',return_value={'choices':[{'message':{'content':'ok'}}]}) as request:
            self.assertEqual(app.llm(c,'instruction','source'),'ok')
            url,h,b=request.call_args.args
            self.assertEqual(url,'https://api.1bitai.ru/v1/chat/completions')
            self.assertEqual(h['Authorization'],'Bearer office')
            self.assertEqual(b['model'],'example-model')
            self.assertEqual(b['messages'][1]['content'],'source')
    def test_no_fallback(self):
        with patch.dict(app.keys,BITAI_TOKEN='',NEWTON_TOKEN='speech'),patch.object(app,'api') as request:
            with self.assertRaises(ValueError):app.llm(dict(provider='bit',bitModel='test'),'a','b')
            request.assert_not_called()

class Review(unittest.TestCase):
    def test_second_pass(self):
        c=dict(model='llama',projects=[dict(name='РоялФуд',aliases='ДиМакс, 3PL, Наталья Грецкова')])
        src='Проверить выгрузку из Tripel в DMAX. В базе Димакси.'
        j=dict(name='meeting.webm')
        no=dict(id=0,confidence='low',reason='нет')
        yes=dict(id=1,confidence='high',evidence='из Tripel в DMAX',reason='Два признака')
        with patch.object(app,'llm',side_effect=[no,yes]) as request:
            self.assertEqual(app.classify(j,c,src),'РоялФуд')
            self.assertEqual(request.call_count,2)
            self.assertIn('DMAX',j['tags'])
            self.assertIn('3PL → Tripel',j['matches'][0])
        with patch.object(app,'llm',return_value=no):
            self.assertFalse(app.classify(j,c,src))
            self.assertTrue(j['uncertain'])
    def test_review(self):
        o=dict(client='',meeting='',context=['','','',''],summary=['Обсудили'],people=[['','','Наталья'],['','','Виктор']],issues=[['Риск','Обмен','']],tasks=[['Проверить обмен','','','']],blocks=[['Обмен','Вопрос','Итог','Статус']],facts=[],decisions=[])
        j=dict(date='2026-12-22')
        prev=['Название клиента: | ООО «ДиМакс Про»\nСторона | Должность | ФИО\nЗаказчик | Руководитель проекта | Наталья Грецкова']
        fills=[dict(key=k,value=v,quote='Проверить обмен') for k,v in [('tasks.0.1','Проверен обмен'),('issues.0.2','Проверить обмен'),('tasks.0.2','31.12.2026')]]
        with patch.object(app,'llm',return_value=dict(fills=fills)):
            app.verify_cells(j,dict(model='llama'),o,'Проверить обмен',prev)
        self.assertEqual(o['people'][0],['Заказчик','Руководитель проекта','Наталья Грецкова'])
        self.assertEqual(o['people'][1][0],app.UNKNOWN)
        self.assertEqual(o['tasks'][0][1],'Проверен обмен')
        self.assertEqual(o['tasks'][0][2],app.UNKNOWN)
        self.assertEqual(o['issues'][0][2],'Проверить обмен')
        self.assertTrue(all(r[i].strip() for _,r,i in app.slots(o)))

class ArchiveOptions(unittest.TestCase):
    def test_check_path(self):
        with tempfile.TemporaryDirectory() as path:
            app.check_local(path)
            self.assertEqual(list(Path(path).iterdir()),[])
            with self.assertRaises(ValueError):app.check_local(str(Path(path)/'missing'))

    def test_legacy(self):
        self.assertEqual(app.storage({'drive':'G:/Проект'})['mode'],'local')
        self.assertEqual(app.storage({'drive':'https://drive.google.com/drive/folders/123'})['mode'],'google')
        self.assertTrue(app.storage({})['attach'])
        self.assertFalse(app.storage({})['xml'])

    def test_attachments_and_files(self):
        for mode,txt,xml,attach in [('local',True,False,False),('local',False,True,True),('local',True,True,False),('none',False,False,False),('none',False,False,True)]:
            with self.subTest(mode=mode,txt=txt,xml=xml,attach=attach), tempfile.TemporaryDirectory() as folder:
                d=app.DATA/'options'
                d.mkdir(exist_ok=True)
                app.write(d/'text.txt','Пример')
                j=dict(id='options',name='a.webm',ext='.webm',date='2026-12-22',project='Проект')
                p=dict(name='Проект',parent='919',drive=folder,storage=dict(mode=mode,txt=txt,xml=xml,attach=attach))
                cfg=dict(projects=[p],model='llama',auto=True,wiki='https://example.org')
                reply=dict(client='Тест',topic='Тема',meeting='',people=[],context=['цель','','',''],summary=['итог'],blocks=[['a','b','c','d']],facts=[],decisions=[],issues=[],tasks=[])
                with patch.object(app,'llm',side_effect=[reply,dict(fills=[])]),patch.object(app,'history',return_value=[]),patch.object(app,'wiki',side_effect=[{'space':{'key':'A'}},{'results':[]},{'id':'10'}]) as wiki,patch.object(app,'attach') as send,patch.object(app.google,'request') as remote:
                    app.run(j,cfg,'new')
                    self.assertTrue(j.get('page'),j)
                    self.assertEqual(send.called,attach)
                    self.assertEqual('ri:attachment' in wiki.call_args.args[-1]['body']['storage']['value'],attach)
                    self.assertEqual(bool(list(Path(folder).glob('*.txt'))),txt)
                    self.assertEqual(bool(list(Path(folder).glob('*.xml'))),xml)
                    remote.assert_not_called()

class RetryLocal(unittest.TestCase):
    def test_failed_google_upload(self):
        p=dict(name='РоялФуд',parent='99',drive='https://drive.google.com/drive/folders/123')
        c=dict(projects=[p],wiki='https://example.org')
        j=dict(id='retry',name='a.webm',ext='.webm',project=p['name'],title='Встреча',file='test',date='2026-12-22',verified=True,route=[c['wiki'],p])
        d=app.DATA/j['id']
        d.mkdir(exist_ok=True)
        app.write(d/'text.txt','Пример')
        app.write(d/'result.json',app.dump(dict(topic='Тема',client='ДиМакс',meeting='22.12.2026',people=[],context=['цель','','',''],summary=['итог'],blocks=[['a','b','c','d']],facts=[],decisions=[],issues=[],tasks=[])))
        with tempfile.TemporaryDirectory() as folder,patch.dict(app.state,config=c),patch.dict(app.jobs,retry=j),patch.object(app,'wiki',side_effect=[{'space':{'key':'A'}},{'results':[]},{'id':'10'}]),patch.object(app,'attach') as attach,patch.object(app.google,'request') as remote,patch.object(app,'llm') as llm:
            app.set_local(j['id'],folder)
            self.assertFalse(list(Path(folder).iterdir()))
            app.run(j,app.state['config'],'publish')
            self.assertEqual(j.get('page'),'10',j)
            self.assertEqual(sorted(f.name for f in Path(folder).iterdir()),['test.txt','test.xml'])
            attach.assert_called_once()
            remote.assert_not_called()
            llm.assert_not_called()
