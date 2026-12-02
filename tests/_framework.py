"""Minimal CPython + MicroPython test framework.

No pytest, no unittest. A test is any module-level function whose name starts
with ``test_``. Sync tests just run; ``async def`` tests are dispatched via
``asyncio.run`` (supported on MicroPython 1.21+).
"""


def _fmt(v):
    try:
        return repr(v)
    except Exception:
        return "<unrepr>"


def assert_equal(actual, expected, msg=None):
    if actual != expected:
        raise AssertionError(msg or f"expected {_fmt(expected)}, got {_fmt(actual)}")


def assert_not_equal(actual, expected, msg=None):
    if actual == expected:
        raise AssertionError(msg or f"expected != {_fmt(expected)}, got {_fmt(actual)}")


def assert_true(x, msg=None):
    if not x:
        raise AssertionError(msg or f"expected truthy, got {_fmt(x)}")


def assert_false(x, msg=None):
    if x:
        raise AssertionError(msg or f"expected falsy, got {_fmt(x)}")


def assert_is(a, b, msg=None):
    if a is not b:
        raise AssertionError(msg or f"{_fmt(a)} is not {_fmt(b)}")


def assert_is_none(x, msg=None):
    if x is not None:
        raise AssertionError(msg or f"expected None, got {_fmt(x)}")


def assert_in(needle, haystack, msg=None):
    if needle not in haystack:
        raise AssertionError(msg or f"{_fmt(needle)} not in {_fmt(haystack)}")


def assert_not_in(needle, haystack, msg=None):
    if needle in haystack:
        raise AssertionError(msg or f"{_fmt(needle)} unexpectedly in {_fmt(haystack)}")


class _Raises:
    def __init__(self, exc_type):
        self.exc_type = exc_type
        self.exception = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"expected {self.exc_type.__name__} to be raised")
        if not issubclass(exc_type, self.exc_type):
            return False
        self.exception = exc
        return True


def assert_raises(exc_type, fn=None, *args, **kwargs):
    """Function form: ``assert_raises(Err, fn, *args)``.
    Context-manager form: ``with assert_raises(Err):``.
    """
    if fn is None:
        return _Raises(exc_type)
    try:
        fn(*args, **kwargs)
    except exc_type:
        return
    except Exception as e:
        raise AssertionError(
            f"expected {exc_type.__name__}, raised {type(e).__name__}: {e}"
        ) from e
    raise AssertionError(f"expected {exc_type.__name__} to be raised")


def _is_coro(obj):
    if obj is None:
        return False
    return type(obj).__name__ in ("coroutine", "generator")


def _run_one(fn):
    result = fn()
    if _is_coro(result):
        import asyncio

        asyncio.run(result)


def run(module):
    name = getattr(module, "__name__", "<module>")
    passed = 0
    failed = 0
    failures = []
    test_names = sorted(n for n in dir(module) if n.startswith("test_"))
    for tname in test_names:
        fn = getattr(module, tname)
        if not callable(fn):
            continue
        full = name + "." + tname
        try:
            _run_one(fn)
            passed += 1
            print("  pass", full)
        except AssertionError as e:
            failed += 1
            failures.append((full, "AssertionError: " + str(e)))
            print("  FAIL", full, "-", str(e))
        except Exception as e:
            failed += 1
            msg = f"{type(e).__name__}: {e}"
            failures.append((full, msg))
            print("  ERROR", full, "-", msg)
    return passed, failed, failures


def run_modules(modules):
    total_p = 0
    total_f = 0
    all_failures = []
    for m in modules:
        print(getattr(m, "__name__", "<module>"))
        p, f, failures = run(m)
        total_p += p
        total_f += f
        all_failures.extend(failures)
    print("-" * 40)
    print(f"{total_p} passed, {total_f} failed")
    if all_failures:
        print("failures:")
        for full, msg in all_failures:
            print("  ", full, "-", msg)
    return 1 if total_f else 0
