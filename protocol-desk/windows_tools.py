"""Native Windows integration, no pip or COM packages needed."""
import ctypes as C
import uuid
P=C.c_void_p
U=C.c_uint32

def protect(data, decrypt=False):
    class Blob(C.Structure):
        _fields_=[('size',U),('buf',P)]
    src=C.create_string_buffer(data)
    inp=Blob(len(data),C.cast(src,P))
    out=Blob()
    fn=C.windll.crypt32.CryptUnprotectData if decrypt else C.windll.crypt32.CryptProtectData
    if not fn(C.byref(inp),None,None,None,None,1,C.byref(out)):
        raise C.WinError()
    try:
        return C.string_at(out.buf,out.size)
    finally:
        C.windll.kernel32.LocalFree(P(out.buf))

def choose_folders(multi=True):
    ole=C.windll.ole32
    def guid(s):return C.create_string_buffer(uuid.UUID(s).bytes_le)
    def check(hr):
        if hr<0:raise OSError(f'Проводник Windows, код 0x{hr&0xffffffff:08x}')
    def method(obj,i,*args):
        table=C.cast(obj,C.POINTER(C.POINTER(P))).contents
        return C.WINFUNCTYPE(C.c_long,P,*args)(table[i])
    check(ole.CoInitializeEx(None,2))
    dialog,items=P(),P()
    try:
        check(ole.CoCreateInstance(guid('DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7'),None,1,
            guid('D57C7288-D4AD-4768-BE02-9D969532D960'),C.byref(dialog)))
        flags=U()
        check(method(dialog,10,P)(dialog,C.byref(flags)))
        # FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_ALLOWMULTISELECT | FOS_PATHMUSTEXIST
        check(method(dialog,9,U)(dialog,flags.value|0x20|0x40|(0x200 if multi else 0)|0x800))
        check(method(dialog,17,C.c_wchar_p)(dialog,'Папки с записями • Ctrl или Shift для выбора нескольких' if multi else 'Папка архива протоколов'))
        user=C.windll.user32
        user.GetForegroundWindow.restype=P
        hr=method(dialog,3,P)(dialog,user.GetForegroundWindow())
        if hr & 0xffffffff == 0x800704C7:return []
        check(hr)
        check(method(dialog,27,P)(dialog,C.byref(items)))
        count=U()
        check(method(items,7,P)(items,C.byref(count)))
        paths=[]
        for i in range(count.value):
            item,path=P(),P()
            check(method(items,8,U,P)(items,i,C.byref(item)))
            try:
                check(method(item,5,U,P)(item,0x80058000,C.byref(path)))
                paths.append(C.wstring_at(path))
            finally:
                if path:ole.CoTaskMemFree(path)
                method(item,2)(item)
        return paths
    finally:
        for obj in (items,dialog):
            if obj:method(obj,2)(obj)
        ole.CoUninitialize()
