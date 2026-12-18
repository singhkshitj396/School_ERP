from contextlib import contextmanager
from contextvars import ContextVar

_current_school = ContextVar("current_school", default=None)
_unscoped = ContextVar("tenant_unscoped", default=True)


def get_current_school():
    return _current_school.get()


def is_unscoped():
    return _unscoped.get()


def activate(school=None, unscoped=False):
    """Set tenant context. Returns tokens to pass to deactivate()."""
    return _current_school.set(school), _unscoped.set(unscoped)


def deactivate(tokens):
    _current_school.reset(tokens[0])
    _unscoped.reset(tokens[1])


@contextmanager
def school_context(school):
    """Scope all TenantManager queries to `school`. school=None -> nothing visible."""
    tokens = activate(school, unscoped=False)
    try:
        yield
    finally:
        deactivate(tokens)


@contextmanager
def unscoped_context():
    """See all schools (Super Admin / maintenance only)."""
    tokens = activate(None, unscoped=True)
    try:
        yield
    finally:
        deactivate(tokens)