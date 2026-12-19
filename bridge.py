"""Development entry point. Production uses an isolated .pyz."""
from pathlib import Path
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from puente.cli import main

if __name__ == "__main__":
    sys.exit(main())
