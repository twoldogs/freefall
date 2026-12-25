"""Run the Windows desktop agent directly from a source checkout."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from freefall.windows_desktop import main

if __name__ == "__main__":
    main()
