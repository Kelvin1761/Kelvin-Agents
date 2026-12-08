"""Load shared isolation when tennis is run as its own pytest root."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
pytest_plugins = ('wongchoi_test_isolation',)
