import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/flow-director"))
from scripts import director_cli


def example(mode="live_wallpaper", approved=False):
    plan = json.loads((ROOT / f"schemas/example_{mode}.json").read_text(encoding="utf-8"))
    if approved:
        plan.setdefault("quote_budget", {})["approved_by_user"] = True
    return plan
