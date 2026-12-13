"""A total HTTP deadline for the synchronous Unix formal worker.

Socket timeouts alone reset between operations. The process timer bounds the
whole original request, including response headers and body, without retries.
"""
from contextlib import contextmanager
import signal
import threading


@contextmanager
def request_deadline(seconds):
    if threading.current_thread() is not threading.main_thread() or not hasattr(signal, 'setitimer'):
        raise RuntimeError('formal_http_deadline_requires_unix_main_thread')
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise RuntimeError('formal_http_deadline_conflicts_with_existing_timer')
    previous = signal.getsignal(signal.SIGALRM)

    def expired(signum, frame):
        raise TimeoutError('Total HTTP request deadline exceeded')

    signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
