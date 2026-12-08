"""Cancellable jobs. Only the GUI thread touches Qt objects."""

import logging
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, SimpleQueue
from threading import Event

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..data.model import AnalysisError, Cancelled

log = logging.getLogger(__name__)


def execute(messages, sequence, cancelled, work):
    def report(message, percent):
        if cancelled.is_set():
            raise Cancelled()
        messages.put((sequence, False, message, percent))

    try:
        if cancelled.is_set():
            raise Cancelled()
        value = work(report)
        if cancelled.is_set():
            raise Cancelled()
    except Exception as error:
        if not isinstance(error, (AnalysisError, Cancelled)):
            log.exception("Worker task failed")
        messages.put((sequence, True, None, error))
    else:
        messages.put((sequence, True, value, None))


class JobRunner(QObject):
    working = Signal(bool)
    progress = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fft")
        self.messages = SimpleQueue()
        self.timer = QTimer(self, interval=18)
        self.timer.timeout.connect(self.deliver)
        self.sequence = 0
        self.active = None
        self.pending = {}

    def start(self, work, succeeded, failed):
        if self.active is not None:
            self.pending[self.active][0].set()
        self.sequence += 1
        self.active = self.sequence
        cancelled = Event()
        self.pending[self.sequence] = cancelled, succeeded, failed
        self.working.emit(True)
        self.pool.submit(execute, self.messages, self.sequence, cancelled, work)
        if not self.timer.isActive():
            self.timer.start()

    @Slot()
    def cancel(self):
        if self.active is not None:
            self.pending[self.active][0].set()
            self.active = None
            self.working.emit(False)

    @Slot()
    def shutdown(self):
        self.cancel()
        self.timer.stop()
        self.pending.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)

    @Slot()
    def deliver(self):
        while self.pending:
            try:
                sequence, finished, first, second = self.messages.get_nowait()
            except Empty:
                return
            if not finished:
                if sequence == self.active:
                    self.progress.emit(first, second)
                continue
            _, succeeded, failed = self.pending.pop(sequence)
            if sequence != self.active:
                continue
            self.active = None
            self.working.emit(False)
            if second is None:
                succeeded(first)
            elif not isinstance(second, Cancelled):
                failed(second)
        self.timer.stop()
