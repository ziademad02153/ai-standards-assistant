"""PhotonX - backend package."""
import os
import sys
from pathlib import Path

# A log line with an Arabic file name or a sign like \u03bc must never stop the work it reports about: when the
# output goes to a file or a service log, Windows gives it an old code page that cannot print them.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="backslashreplace")


def _cpp_runtime(name: str = "msvcp140.dll") -> tuple:
    """Version of the C++ runtime of Microsoft that programs find on this computer, and the same as a text."""
    import ctypes
    path, data = ctypes.create_unicode_buffer(1024), ctypes.create_string_buffer(8192)
    found, size = ctypes.POINTER(ctypes.c_uint32)(), ctypes.c_uint()
    try:
        runtime = ctypes.WinDLL(name)
    except OSError:
        return (0, 0), "none"
    ctypes.windll.kernel32.GetModuleFileNameW(ctypes.c_void_p(runtime._handle), path, len(path))
    windows = ctypes.windll.version
    if not (windows.GetFileVersionInfoW(path, 0, len(data), data) and windows.VerQueryValueW(data, "\\", ctypes.byref(found), ctypes.byref(size))):
        return (99, 0), path.value  # not to be read: let the site try
    version = found[2] >> 16, found[2] & 0xFFFF
    return version, "%d.%d in %s" % (*version, path.value)


# Some packages need it. Without it the site does not start, and one older than 14.40 ends the whole program at the first
# question, without a word.
if sys.platform == "win32":
    _version, _found = _cpp_runtime()
    if _version < (14, 40):
        sys.exit(f"The C++ runtime of Microsoft is missing on this computer or too old (found: {_found}, needed: 14.40 or newer). "
                 "Install the newest one from https://aka.ms/vc14/vc_redist.x64.exe and start RAGURA again.")

# The settings of this machine (such as the address of its Ollama server) stand in the file .env beside run.bat. It is
# not part of the repository; .env.example lists what can stand there. A variable of the system itself comes first.
_settings = Path(__file__).resolve().parent.parent / ".env"
if _settings.is_file():
    for _line in _settings.read_text(encoding="utf-8-sig").splitlines():
        _name, _, _value = (_part.strip() for _part in _line.partition("="))
        if _value and not _name.startswith("#"):
            os.environ.setdefault(_name, _value)
