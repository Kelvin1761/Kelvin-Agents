"""Re-export of the single AU venue-alias dedupe definition.

The real code lives in au_racing_engine/formguide_dedupe.py so the engine package stays self-contained
(tests copy the package elsewhere). Shared scripts such as inject_fact_anchors import it from here.
"""
import importlib.util as _ilu
from pathlib import Path as _Path

_SRC = _Path(__file__).resolve().parent.parent / "skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/formguide_dedupe.py"
_spec = _ilu.spec_from_file_location("_au_formguide_dedupe_impl", _SRC)
_mod = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
globals().update({k: v for k, v in vars(_mod).items() if not k.startswith("__")})
