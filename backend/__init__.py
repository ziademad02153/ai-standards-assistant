"""PhotonX - backend package."""
import os
import sys
from pathlib import Path

# A log line with an Arabic file name or a sign like \u03bc must never stop the work it reports about: when the
# output goes to a file or a service log, Windows gives it an old code page that cannot print them.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="backslashreplace")

# The settings of this machine (such as the address of its Ollama server) stand in the file .env beside run.bat. It is
# not part of the repository; .env.example lists what can stand there. A variable of the system itself comes first.
_settings = Path(__file__).resolve().parent.parent / ".env"
if _settings.is_file():
    for _line in _settings.read_text(encoding="utf-8-sig").splitlines():
        _name, _, _value = (_part.strip() for _part in _line.partition("="))
        if _value and not _name.startswith("#"):
            os.environ.setdefault(_name, _value)
