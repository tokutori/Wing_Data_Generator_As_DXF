"""Per-call timing and source proofs. No Fusion calls or cross-event audits."""
from contextlib import contextmanager
from contextvars import ContextVar
import functools
import hashlib
import copy
import json
from pathlib import Path
import sys
import time
from types import ModuleType

_name = '_wing_performance_' + hashlib.sha256(str(Path(__file__).parent.resolve()).encode()).hexdigest()[:16]
if _name not in sys.modules:
    state = ModuleType(_name)
    state.current = ContextVar(_name, default=None)
    sys.modules[_name] = state
_current = sys.modules[_name].current


@contextmanager
def stage(name, timings, *, optimize=True):
    """A synchronous boundary. All reused proofs are rechecked before return."""
    context = dict(name=name, timings=timings, optimize=optimize and name != 'close',
                   boundary=False, stamps={}, audits={}, verifiers={}, memo={})
    token = _current.set(context)
    failure = None
    try:
        yield
    except Exception as error:
        failure = error
        raise
    finally:
        try:
            if context['optimize']:
                context['optimize'] = False
                context['boundary'] = True
                context['stamps'].clear()
                for verify in list(context['verifiers'].values()):
                    try:
                        verify()
                    except Exception as audit_error:
                        if failure is not None:
                            raise audit_error from failure
                        raise
        finally:
            _current.reset(token)


@contextmanager
def span(name):
    context = _current.get()
    if context is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        key = context['name'] + '.' + name
        row = context['timings'].setdefault(key, dict(calls=0, seconds=0.0))
        row['calls'] += 1
        row['seconds'] += time.perf_counter() - started


def timed(name):
    def decorate(function):
        @functools.wraps(function)
        def measured(*args, **kwargs):
            with span(name):
                return function(*args, **kwargs)
        return measured
    return decorate


def call(name, function, *args, **kwargs):
    with span(name):
        return function(*args, **kwargs)


def invalidate():
    """Use before irreversible boundaries and after ready-save confirmation."""
    context = _current.get()
    if context:
        context['audits'].clear()
        context['memo'].clear()
        context['stamps'].clear()
        context.pop('cached_front_context',None)


def audit(key, verify, quick):
    context = _current.get()
    if context is None or not context['optimize']:
        return verify()
    context['verifiers'][key] = verify
    current = quick()
    previous = context['audits'].get(key)
    if previous is None or previous[1] != current:
        verify()
        context['audits'][key] = (verify, quick())


def finish_audits(keys):
    """Complete outstanding checks for an owner before its synchronous transfer."""
    context = _current.get()
    if context is None:
        return
    for key in keys:
        verifier = context['verifiers'].get(key)
        if verifier is not None:
            verifier()
            del context['verifiers'][key]
        context['audits'].pop(key, None)


def memo(key, read):
    context = _current.get()
    if context is None or not context['optimize']:
        return read()
    if key not in context['memo']:
        context['memo'][key] = read()
    return context['memo'][key]


def read_source_stamp(schema, document, reader):
    """Share actual source values, never a caller's baseline or its verdict.

    Each verifier still compares its own baseline. Exit verifiers share one
    newly acquired value per identical schema/document, after clearing inputs.
    Only read-only source verifiers may call this; work/output stamps stay raw.
    """
    context = _current.get()
    if context is None or not (context['optimize'] or context['boundary']):
        return reader()
    identity = source_identity(document)
    if identity is None:
        return reader()
    key = (schema, id(document), identity)
    if key not in context['stamps']:
        value = reader()
        json.dumps(value, allow_nan=False)  # No native API objects in values.
        context['stamps'][key] = copy.deepcopy(value)
    return copy.deepcopy(context['stamps'][key])


def source_identity(document):
    if not document or not document.isValid:
        return None
    file = document.dataFile
    return (bool(document.isModified), file.id if file else None,
            file.versionNumber if file else None, file.name if file else None)
