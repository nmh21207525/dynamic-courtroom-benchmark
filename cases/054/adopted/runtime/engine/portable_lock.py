"""Native flock-compatible serialization with read-only Windows status checks."""
import os

if os.name!='nt':
    import fcntl
else:
    import msvcrt
    class Fcntl:
        LOCK_EX=2;LOCK_NB=4;LOCK_UN=8
        def flock(self,fd,flags):
            position=os.lseek(fd,0,os.SEEK_CUR)
            try:
                if os.fstat(fd).st_size==0:os.write(fd,b'0')
                os.lseek(fd,0,os.SEEK_SET)
                mode=msvcrt.LK_UNLCK if flags&self.LOCK_UN else msvcrt.LK_NBLCK if flags&self.LOCK_NB else msvcrt.LK_LOCK
                try:msvcrt.locking(fd,mode,1)
                except OSError as error:raise BlockingIOError(str(error)) from error
            finally:os.lseek(fd,position,os.SEEK_SET)
    fcntl=Fcntl()


def process_alive(pid):
    if os.name!='nt':
        try:os.kill(pid,0);return True
        except OSError:return False
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x1000,False,int(pid))
    if not handle:return False
    try:
        code=wintypes.DWORD()
        return bool(kernel.GetExitCodeProcess(handle,ctypes.byref(code))) and code.value==259
    finally:kernel.CloseHandle(handle)
