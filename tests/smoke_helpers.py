"""Shared setup for the standalone smoke scripts."""
import importlib.util
from pathlib import Path
import sys


def load_launcher(name: str):
    """Load the patchable progressor facade under a test-specific module name."""
    path = Path(__file__).resolve().parents[1] / "progressor.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
