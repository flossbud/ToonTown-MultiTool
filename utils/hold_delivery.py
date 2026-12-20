"""An input hold and its actual sends change together.

The router and a GUI drain share the service lock. On the calling thread
only, collect notifications until the outermost operation has let it go.
In particular, a backend reporting an error has already released its own
lock but may still be inside the hold lock.
"""
from contextlib import contextmanager, nullcontext
from threading import local

_state = local()


def after_delivery(fn, *args, **kwargs):
    pending = getattr(_state, "pending", None)
    if pending is None:
        fn(*args, **kwargs)
    else:
        pending.append((fn, args, kwargs))


def prepared_routes():
    """Window to prepared Wine destination, or None outside a hold send."""
    return getattr(_state, "routes", None)


@contextmanager
def hold_delivery(lock, routes, *, gate=None):
    previous = prepared_routes()
    if previous is None:
        _state.pending = []
    try:
        with gate if gate is not None else nullcontext(), lock:
            _state.routes = routes
            try:
                yield
            finally:
                _state.routes = previous
    finally:
        if previous is None:
            pending = _state.pending
            del _state.pending
            for fn, args, kwargs in pending:
                fn(*args, **kwargs)
