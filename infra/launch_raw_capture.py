"""Start the versioned bridge package with the isolated Windows Python runtime."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    from mt5_bridge_ro.capture_windows import main

    main()
