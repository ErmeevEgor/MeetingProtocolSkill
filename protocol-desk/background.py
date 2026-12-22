import os,sys,runpy,traceback,ctypes
from pathlib import Path
root=Path(__file__).resolve().parent
os.chdir(root)
sys.path.insert(0,str(root))
try:
    log=Path.home()/'.protocol-desk'
    log.mkdir(exist_ok=True)
    sys.stdout=sys.stderr=(log/'startup.log').open('w',encoding='utf-8',buffering=1)
    runpy.run_path('app.py',run_name='__main__')
except Exception as exc:
    traceback.print_exc()
    ctypes.windll.user32.MessageBoxW(None,str(exc)+'\n'+str(log/'startup.log'),'Protocol Desk',16)
