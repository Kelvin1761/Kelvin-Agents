"""Use the same official power injection, with the age-eligible v5.2 scoring days."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / ".agents/skills/shared_racing/scripts"))
import power_precheck

if __name__ == "__main__":
    if "--window" not in sys.argv or sys.argv[sys.argv.index("--window") + 1] != "dev":
        raise ValueError("dev only")
    power_precheck.HKJC_V5 = HERE / "age_ruler.py"
    sys.exit(power_precheck.main())
