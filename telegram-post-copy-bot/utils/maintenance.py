"""Coordinate updates with running copy and download operations."""

_updating = False
_active = set()


def is_updating():
    return _updating


def begin_work(key):
    if _updating or key in _active:
        return False
    _active.add(key)
    return True


def end_work(key):
    _active.discard(key)


def begin_update():
    global _updating
    if _updating or _active:
        return False
    _updating = True
    return True


def end_update():
    global _updating
    _updating = False
