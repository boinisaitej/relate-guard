"""Tiny route registry used by the HTTP layer."""
ROUTES = {}


def route(spec):
    """Register a handler for a 'METHOD /path' spec."""
    def wrap(fn):
        ROUTES[spec] = fn
        return fn
    return wrap
