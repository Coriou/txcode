"""Repeat the normal browser test with the three rows shown in the guide."""
from pathlib import Path
import json
import os

assert os.environ["GITHUB_ACTIONS"] == "true"
rows = [line.strip() for line in Path("tx/README").read_text().splitlines() if line.startswith("    ")]
assert rows == ["acp", "--approval-mode", "always-ask"]
form = Path("apps/web/src/components/settings/AddProviderInstanceDialog.environment.browser.test.tsx")
text = form.read_text()
old = 'const commandArgs = ["--profile", "acp", " literal $(value) ; ", ""];'
assert text.count(old) == 1
form.write_text(text.replace(old, f"const commandArgs = {json.dumps(rows)};").replace('"dsh"', '"omp"'))
