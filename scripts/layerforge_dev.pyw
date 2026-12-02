"""LayerForge development launcher: the normal LayerForge window, run from this source tree.

Double-click (or use the "LayerForge (dev)" shortcut from scripts/install_dev_shortcut.ps1).  It runs
with the project venv's pythonw.exe, so no console or terminal is needed and nothing is rebuilt.  The
window's "Restart" button loads Python changes; static UI changes only need a page reload.
Arguments are passed on (e.g. --workspace, --port, --no-browser).
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from layerforge_l1.app.launcher import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["--dev", *sys.argv[1:]]))
