import sys, runpy, urllib.request, hashlib, zipfile, io
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
ff=Path('ffmpeg.exe')
if not ff.exists():
    print('Downloading FFmpeg for local video conversion...')
    url='https://files.pythonhosted.org/packages/2c/c6/fa760e12a2483469e2bf5058c5faff664acf66cadb4df2ad6205b016a73d/imageio_ffmpeg-0.6.0-py3-none-win_amd64.whl'
    b=urllib.request.urlopen(url,timeout=180).read()
    if hashlib.sha256(b).hexdigest()!='02fa47c83703c37df6bfe4896aab339013f62bf02c5ebf2dce6da56af04ffc0a':raise ValueError('FFmpeg checksum')
    z=zipfile.ZipFile(io.BytesIO(b))
    temp=ff.with_suffix('.tmp')
    temp.write_bytes(z.read(next(n for n in z.namelist() if n.endswith('.exe') and 'ffmpeg' in n)))
    temp.replace(ff)
runpy.run_path('app.py',run_name='__main__')
