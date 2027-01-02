"""Optional Kaggle filename for launching the compiled MoonBit server."""
import os
from pathlib import Path

if __name__ == "__main__":
    os.execlp("node", "node", str(Path(__file__).with_name("aurazan.cjs")))
