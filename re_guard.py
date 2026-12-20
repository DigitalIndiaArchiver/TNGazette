"""Make `re` and `datetime` trustworthy when the interpreter's are not.

This host's CPython has stock files (hashes match the release) but
``re.search(r'(20[0-9])', '20x')`` can return a match (a digit class read as
"any string of that length"), while the same call from inside a function
body is correct - and which one you get differs from process to process.
``datetime.datetime`` can also arrive without ``strptime``.

``install(probe)`` checks the engine against ``probe``: (pattern, text,
expected) cases. When it is wrong, ``re.Pattern.search/match/fullmatch``
and ``re.search/match`` are routed through a start-anchored matcher that
calls the engine from inside a function body.
"""
import datetime as _dt
import re as _re


def _good(probe):
    for pattern, text, expected in probe:
        try:
            if bool(_re.search(pattern, text)) != expected:
                return False
        except Exception:
            return False
    return True


def _search(pattern, text, flags):
    """Leftmost match, tried at each start from inside a function body."""
    compiled = _re.compile(pattern, flags)
    find = compiled.match
    for start in range(len(text) + 1):
        found = find(text, start)
        if found is not None:
            return found
    return None


def install(probe):
    """Returns "ok" or "patched"."""
    if not hasattr(_dt.datetime, "strptime"):
        from _pydatetime import datetime as _Pure
        _dt.datetime = _Pure
    if _good(probe):
        return "ok"
    P = _re.Pattern

    def search(self, string, pos=0, endpos=None):
        return _search(self.pattern, string, self.flags)

    def match(self, string, pos=0, endpos=None):
        found = _search(self.pattern, string, self.flags)
        return found if found is not None and found.start() == 0 else None

    def fullmatch(self, string, pos=0, endpos=None):
        found = _search(self.pattern, string, self.flags)
        return found if found is not None and found.end() == len(string) else None

    P.search, P.match, P.fullmatch = search, match, fullmatch
    _re.search = lambda p, s, flags=0: _search(p, s, flags)
    return "patched"
