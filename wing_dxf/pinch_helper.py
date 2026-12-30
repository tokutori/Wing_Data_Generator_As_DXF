"""macOS trackpad pinch support via an in-process Objective-C bridge.

Tk (8.6 and 9.0 alike) never delivers trackpad magnification
gestures to Python: Tk's Aqua view class (TKContentView) does not
implement magnifyWithEvent: and gesture events exist only as a
draft proposal (TIP 570).  A separate helper process cannot
receive the gestures either -- macOS delivers them only to the
application whose window is under the pointer, and that is this
process itself (an NSEvent global monitor in another process
receives nothing, as verified on the target machine).  So on
macOS this module uses ctypes to add a magnifyWithEvent: method
to TKContentView inside the running process.  The method only
records the magnification deltas; the settings dialog's poll
loop turns them into canvas zooms at the pointer position.
Off macOS, or if the bridge cannot be installed, pinch simply
stays off and everything else works as before.
"""

import ctypes
import sys

_PENDING = []
_BRIDGE_INSTALLED = False
_IMP_CALLBACK = None


def _install_bridge():
    """Add magnifyWithEvent: to TKContentView.  Returns success."""
    global _BRIDGE_INSTALLED, _IMP_CALLBACK
    if _BRIDGE_INSTALLED:
        return True
    if sys.platform != 'darwin':
        return False
    try:
        objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.class_addMethod.restype = ctypes.c_bool
        objc.class_addMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_void_p, ctypes.c_char_p]
        msg_send_double = ctypes.cast(
            objc.objc_msgSend,
            ctypes.CFUNCTYPE(ctypes.c_double, ctypes.c_void_p,
                             ctypes.c_void_p))
        sel_magnification = objc.sel_registerName(b'magnification')
        imp_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_void_p)

        def magnify(_self, _cmd, event):
            try:
                delta = msg_send_double(event, sel_magnification)
                if len(_PENDING) < 512:
                    _PENDING.append(delta)
            except Exception:
                pass

        _IMP_CALLBACK = imp_type(magnify)
        view_class = objc.objc_getClass(b'TKContentView')
        if not view_class:
            return False
        added = objc.class_addMethod(
            view_class, objc.sel_registerName(b'magnifyWithEvent:'),
            ctypes.cast(_IMP_CALLBACK, ctypes.c_void_p), b'v@:@')
        _BRIDGE_INSTALLED = bool(added)
        return _BRIDGE_INSTALLED
    except Exception:
        return False


class PinchHelper:
    """Feeds recorded magnification deltas to the preview canvases."""

    def __init__(self, canvases):
        self._canvases = list(canvases)
        self._active = False

    def available(self):
        return sys.platform == 'darwin'

    def start(self):
        if self._active:
            return True
        if not self.available():
            return False
        self._active = _install_bridge()
        return self._active

    def _pointer(self):
        if not self._canvases:
            return None
        try:
            return self._canvases[0].winfo_pointerxy()
        except Exception:
            return None

    def poll(self):
        """Apply the accumulated pinch since the last poll (0 or 1)."""
        if not _PENDING:
            return 0
        deltas = _PENDING[:]
        del _PENDING[:]
        factor = 1. + sum(deltas)
        if factor <= 0.1 or factor == 1.:
            return 0
        factor = min(max(factor, 0.5), 2.)
        pointer = self._pointer()
        if pointer is None:
            return 0
        x, y = pointer
        for canvas in self._canvases:
            try:
                left = canvas.winfo_rootx()
                top = canvas.winfo_rooty()
                inside = (left <= x < left + canvas.winfo_width()
                          and top <= y < top + canvas.winfo_height())
            except Exception:
                continue
            if inside:
                canvas._zoom_at(int(x - left), int(y - top), factor)
                return 1
        return 0

    def stop(self):
        self._active = False
        del _PENDING[:]
