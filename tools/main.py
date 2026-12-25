import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unires.cli import main

main()
