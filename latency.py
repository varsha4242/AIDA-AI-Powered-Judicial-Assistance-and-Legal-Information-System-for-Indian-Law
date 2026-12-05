"""Bounded background work: timeouts release the HTTP waiter, not the running task."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import BoundedSemaphore
import time
_POOL=ThreadPoolExecutor(max_workers=2)
_SLOTS=BoundedSemaphore(2)
class WorkTimeout(RuntimeError): pass

def bounded_call(fn, *args, seconds=55, **kwargs):
    if not _SLOTS.acquire(blocking=False):
        raise WorkTimeout('The assistant is busy. Please retry shortly.')
    def run():
        try: return fn(*args, **kwargs)
        finally: _SLOTS.release()
    try: future=_POOL.submit(run)
    except BaseException:
        _SLOTS.release()
        raise
    try: return future.result(timeout=seconds)
    except TimeoutError:
        # Do not release the slot until work really ends; prevents unlimited stuck threads.
        raise WorkTimeout('The answer exceeded the waiting limit. Please retry with a shorter question.') from None
