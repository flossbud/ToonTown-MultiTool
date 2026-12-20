"""Route diagnostics from a background job without redirecting process streams."""
from contextvars import ContextVar

# Only the daemon running the job has an outbox. Regular callers, including
# the GUI draining the queue, keep their normal logging behaviour.
outbox = ContextVar("worker_outbox", default=None)


def report(data):
    """Return True if a GUI job will handle the message on its owner's thread."""
    queue = outbox.get()
    if queue is None:
        return False
    queue.put(("message", data))
    return True


def write(message):
    queue = outbox.get()
    if queue is None:
        print(message)
    else:
        queue.put(("log", message))
