"""Select the local CAD interpreter without importing its binary packages."""
import os
import sys


def cad_python():
    """Keep venv symlinks intact and make the path independent of worker cwd."""
    override = os.environ.get("STEPDRAFT_CAD_PYTHON")
    return os.path.abspath(os.path.expanduser(override)) if override else sys.executable
