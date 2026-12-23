"""Judge vs human agreement on 30 hand-labelled outputs."""
import json

import yaml

from . import judge
from .agent import run_agent
from .config import ROOT, load_yaml

OUTPUTS = ROOT / "data/calibration/outputs.yaml"
REPORT = ROOT / "data/calibration/report.json"


def make_outputs() -> None:
    """30 items: a mix of the good and the weak prompt, so there are good and bad replies."""
    if OUTPUTS.exists():
        raise SystemExit("outputs.yaml already exists; not overwriting your labels")
    cases = load_yaml("data/golden.v1.yaml")["cases"]
    picked = (cases[::2] + cases[1::4])[:30]
    prompts = [(ROOT / f"prompts/{n}.txt").read_text() for n in ("support_v1", "support_bad")]
    items = []
    for i, case in enumerate(picked):
        result = run_agent(prompts[i % 3 == 0], case["input"])
        items.append({"id": f"c{i + 1:02d}", "input": case["input"], "expected": case["behaviour"],
                      "reply": result["output"], "human_label": None})
    OUTPUTS.write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True, width=120),
                       encoding="utf-8")


def load_items() -> list[dict]:
    return yaml.safe_load(OUTPUTS.read_text(encoding="utf-8"))


def save_items(items) -> None:
    OUTPUTS.write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True, width=120),
                       encoding="utf-8")


def kappa(pairs: list[tuple[bool, bool]]) -> tuple[float, float | None]:
    """Return (percent agreement, Cohen's kappa). Kappa is None when it is undefined."""
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    a_yes = sum(a for a, _ in pairs) / n
    b_yes = sum(b for _, b in pairs) / n
    chance = a_yes * b_yes + (1 - a_yes) * (1 - b_yes)
    value = None if chance == 1 else round((observed - chance) / (1 - chance), 3)
    return round(100 * observed, 1), value


def calibrate(repeats: int = 5) -> dict:
    items = load_items()
    missing = [i["id"] for i in items if i["human_label"] not in ("pass", "fail")]
    if missing:
        raise ValueError(f"{len(missing)} of {len(items)} items still need your label "
                         "(run: python -m agentproof.cli label)")
    runs = [[judge.judge(i["input"], i["expected"], i["reply"], seed) for i in items]
            for seed in range(repeats)]
    agreements = [kappa([(v, i["human_label"] == "pass") for v, i in zip(run, items)]) for run in runs]
    flips = sum(len({run[x] for run in runs}) > 1 for x in range(len(items)))
    report = {"judge_id": judge.judge_id(), "items": len(items),
              "agreement_pct": agreements[0][0], "kappa": agreements[0][1],
              "repeats": repeats, "items_with_changing_verdict": flips,
              "agreement_range_pct": [min(a for a, _ in agreements), max(a for a, _ in agreements)],
              "disagreements": [i["id"] for v, i in zip(runs[0], items)
                                if v != (i["human_label"] == "pass")]}
    REPORT.write_text(json.dumps(report, indent=2))
    return report


def current_report() -> dict:
    if REPORT.exists():
        report = json.loads(REPORT.read_text())
        if report["judge_id"] == judge.judge_id():
            return report
    return {"status": "pending: human labels not yet provided for this judge"}
