import os
import threading
from contextlib import contextmanager


class OcrBusy(Exception):
    pass


class OcrGate:
    def __init__(self, workers: int, max_waiting: int, max_wait_seconds: float):
        self._capacity = threading.BoundedSemaphore(workers + max_waiting)
        self._workers = threading.BoundedSemaphore(workers)
        self._max_wait = max_wait_seconds

    @contextmanager
    def slot(self):
        if not self._capacity.acquire(blocking=False):
            raise OcrBusy
        try:
            if not self._workers.acquire(timeout=self._max_wait):
                raise OcrBusy
            try:
                yield
            finally:
                self._workers.release()
        finally:
            self._capacity.release()


ocr_gate = OcrGate(
    workers=max(1, int(os.getenv("OCR_WORKERS") or 1)),
    max_waiting=max(0, int(os.getenv("OCR_MAX_WAITING") or 3)),
    max_wait_seconds=float(os.getenv("OCR_MAX_WAIT_SECONDS") or 5),
)
