"""A process-main-thread HTTP attempt has one wall-clock deadline, no orphan thread."""
import contextlib,signal,threading
@contextlib.contextmanager
def deadline(seconds):
    if threading.current_thread() is not threading.main_thread():raise RuntimeError('HTTP requests require a dedicated worker main thread')
    def expired(signum,frame):raise TimeoutError('Total API attempt deadline exceeded')
    old_handler=signal.getsignal(signal.SIGALRM)
    old_timer=signal.setitimer(signal.ITIMER_REAL,0)
    if old_timer[0]:raise RuntimeError('Unexpected nested wall-clock timer')
    signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,seconds)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old_handler)
