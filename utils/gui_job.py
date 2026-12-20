"""Run a blocking operation without tying a Qt object's lifetime to its exit."""
from queue import Empty, SimpleQueue
from threading import Event, Thread

from PySide6.QtCore import QObject, QTimer, Signal

from utils.worker_output import outbox


def _run(queue, stop, work, args):
    # No owner, Qt callbacks or exceptions with live tracebacks in the queue.
    outbox.set(queue)
    try:
        result = work(stop, *args)
    except Exception:
        # Never let threading.excepthook write to stderr during shutdown.
        result = None
    queue.put(("done", result))


class GuiJob(QObject):
    """One job at a time. Only the GUI owns the timer and dispatches results.

    Pass a module function and non-Qt arguments to start(). The function
    receives a cancellation Event first and returns plain data. None means
    the worker could not start or raised an unexpected exception.
    """

    message = Signal(object)
    finished = Signal(object)

    def __init__(self, parent, name):
        super().__init__(parent)
        self._name = name
        self._queue = None
        self._stop = Event()
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self._queue is not None

    def start(self, work, *args):
        if self.busy or self._stop.is_set():
            return False
        self._queue = SimpleQueue()
        try:
            Thread(target=_run, name=self._name, daemon=True,
                   args=(self._queue, self._stop, work, args)).start()
        except RuntimeError:
            self._queue.put(("done", None))
        self._timer.start()
        return True

    def _poll(self):
        queue = self._queue
        while queue is not None and queue is self._queue:
            try:
                kind, data = queue.get_nowait()
            except Empty:
                return
            if kind == "done":
                self._timer.stop()
                self._queue = None
                self.finished.emit(data)
                return
            if kind == "log":
                try:
                    print(data)
                except (OSError, ValueError):
                    pass
            else:
                self.message.emit(data)

    def shutdown(self, *, save_message=None):
        self._stop.set()
        self._timer.stop()
        queue, self._queue = self._queue, None
        if save_message is not None and queue is not None:
            # Snapshot the backlog. Never wait for a producer or dispatch a
            # completion, progress signal or UI callback during shutdown.
            for _ in range(queue.qsize()):
                try:
                    kind, data = queue.get_nowait()
                except Empty:
                    break
                if kind == "message":
                    save_message(data)
