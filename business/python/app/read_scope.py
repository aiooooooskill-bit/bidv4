"""Reuse read results and the SQLite connection within one runner operation."""
from collections.abc import Callable, Hashable
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from sqlite3 import Connection


class _SharedConnection:
    def __init__(self, connection: Connection):
        object.__setattr__(self, '_connection', connection)

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def __setattr__(self, name, value):
        setattr(self._connection, name, value)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, *exception):
        return self._connection.__exit__(*exception)

    def close(self):
        pass  # The read scope owns the connection.


class _ReadScope:
    def __init__(self):
        self.cache = {}
        self.connection: _SharedConnection | None = None


_active: ContextVar[_ReadScope | None] = ContextVar('read_scope', default=None)


@contextmanager
def read_scope():
    scope = _ReadScope()
    token = _active.set(scope)
    try:
        yield
    finally:
        _active.reset(token)
        scope.cache.clear()
        if scope.connection is not None:
            scope.connection._connection.close()


def cached[T](compute: Callable[..., T], *args: Hashable, copy_result: bool = False) -> T:
    scope = _active.get()
    if scope is None:
        return compute(*args)
    key = (compute, args)
    if key not in scope.cache:
        scope.cache[key] = compute(*args)
    result = scope.cache[key]
    return deepcopy(result) if copy_result else result


def scoped_connection(connect: Callable[[], Connection]) -> Connection | _SharedConnection:
    scope = _active.get()
    if scope is None:
        return connect()
    if scope.connection is None:
        scope.connection = _SharedConnection(connect())
    return scope.connection
