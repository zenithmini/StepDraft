"""Find optional native converters without executing Windows shell scripts."""
import os
from pathlib import Path
import shutil
import sys


def locate(name):
    folder = os.getenv("LIBREDWG_BIN")
    if sys.platform != "win32":
        return shutil.which(name, path=folder or None)
    # shutil.which on Windows can include the process working directory,
    # BAT and CMD entries. Only run native executables from absolute paths.
    directories = [folder] if folder else os.get_exec_path()
    for entry in directories:
        directory = Path(entry.strip('"'))
        if not directory.is_absolute():
            continue
        executable = directory / (name + ".exe")
        try:
            if not folder and directory.resolve() == Path.cwd().resolve():
                continue
            if executable.is_file():
                return str(executable)
        except (OSError, RuntimeError):
            continue
    return None
