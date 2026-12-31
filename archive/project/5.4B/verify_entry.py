"""The isolated-mode entry point exposes only this extracted directory plus the standard library."""
from pathlib import Path
import sys
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify
if not __debug__:raise RuntimeError("Assertions are required")
verify.verify_files()
verify.verify()
