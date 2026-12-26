"""User-scoped encryption for application credentials."""
def protected(data, *, save):
    """Windows user-scoped DPAPI, with UI disabled even when invoked by the launcher."""
    import ctypes as c
    from ctypes.wintypes import DWORD

    class Blob(c.Structure):
        _fields_ = [("length", DWORD), ("data", c.c_void_p)]

    buf = c.create_string_buffer(data)
    source = Blob(len(data), c.addressof(buf))
    dest = Blob()
    api = c.windll.crypt32
    crypt = api.CryptProtectData if save else api.CryptUnprotectData
    if not crypt(c.byref(source), None, None, None, None, 1, c.byref(dest)):
        raise OSError("Credential unavailable to this Windows account")
    try:
        return c.string_at(dest.data, dest.length)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(dest.data))
