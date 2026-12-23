"""Replace test names typed into EVIDENCE.md with the real pytest output from this computer."""
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
run = subprocess.run([sys.executable, "-m", "pytest", "-v", "-p", "no:warnings"], cwd=root,
                     capture_output=True, text=True, encoding="utf-8", errors="replace")
if run.returncode != 0:
    sys.exit(run.stdout + "\nTests failed, so EVIDENCE.md was not changed.")

real = {m.group(1): m.group(0) for m in re.finditer(r"^\S+::(\w+) PASSED.*$", run.stdout, re.M)}
path = root / "EVIDENCE.md"
text = path.read_text(encoding="utf-8")
text, count = re.subn(r"^(?:\S+::)?(test_\w+) PASSED.*$",
                      lambda m: real.get(m.group(1), m.group(0)), text, flags=re.M)

marker = "\n## Full test run\n"
summary = run.stdout.strip().splitlines()[-1]
text = text.split(marker)[0].rstrip() + f"\n{marker}\n```\n" + "\n".join(real.values()) + f"\n{summary}\n```\n"
path.write_text(text, encoding="utf-8")
print(f"Updated {count} proof lines and added the full test run. {summary}")
