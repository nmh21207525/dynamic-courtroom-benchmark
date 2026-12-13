"""Bound one HTTP attempt, including DNS/TLS/headers/body, by elapsed time."""
from contextlib import contextmanager
from functools import wraps
import signal
import threading
import time

POLICY = 'fresh8-total-call-deadline-600-v1-20261211'
SECONDS = 600.0


@contextmanager
def elapsed_budget(seconds=SECONDS):
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('total_deadline_requires_owned_main_thread_no_request_sent')
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    if previous_timer[0]:
        raise RuntimeError('existing_alarm_requires_investigation_no_request_sent')
    started = time.monotonic()

    def expired(signum, frame):
        raise TimeoutError('The read operation timed out; total HTTP attempt deadline reached')

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


def bounded(request, seconds=SECONDS):
    @wraps(request)
    def send(self, body):
        with elapsed_budget(seconds):
            return request(self, body)
    send._fresh8_total_deadline = POLICY
    return send


def install():
    from engine import llm
    request = llm.ResponsesBackend._request
    if getattr(request, '_fresh8_total_deadline', None) != POLICY:
        llm.ResponsesBackend._request = bounded(request)
