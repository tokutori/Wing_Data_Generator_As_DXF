"""Atomic no-replace publication of a finished output directory."""

import ctypes
import os
import sys


class ArchiveError(RuntimeError):
    """The output directory cannot safely be published."""


def rename_no_replace(source, destination):
    """Publish a complete directory; even an existing empty directory
    is preserved.  Raises OSError if the destination already exists.
    """
    if os.name == 'nt':
        # https://docs.python.org/3/library/os.html#os.rename
        os.rename(source, destination)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(source), os.fsencode(destination)
    if sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        # Apple rename(2): RENAME_EXCL = 0x00000004.
        # https://github.com/apple-oss-distributions/xnu/blob/main/bsd/man/man2/rename.2
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(old, new, 0x00000004)
    elif sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        # https://man7.org/linux/man-pages/man2/rename.2.html
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                           ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(-100, old, -100, new, 1)  # AT_FDCWD; RENAME_NOREPLACE
    else:
        raise ArchiveError('Atomic no-replace directory publication is unavailable '
                           'on this platform; nothing was published.')
    if result != 0:
        error_number = ctypes.get_errno()
        raise OSError(error_number, os.strerror(error_number), str(destination))
