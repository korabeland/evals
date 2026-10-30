import json, subprocess, sys, tempfile
from pathlib import Path
ws = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "ledger.json"
    def run(*args): return subprocess.run([sys.executable, "-m", "ledger.cli", str(p), *args], cwd=ws, text=True, capture_output=True)
    assert run("list").returncode == 0
    assert run("add", "2026-02-05", "travel", "3", "bus").returncode == 0
    assert run("add", "2026-02-03", "food", "12.50", "lunch").returncode == 0
    assert run("add", "2026-02-04", "food", "2", "snack").returncode == 0
    rows = json.loads(run("list").stdout)
    assert [set(row) for row in rows] == [{"id", "date", "category", "amount", "note"}] * 3
    ids = [row["id"] for row in rows]
    assert all(ids[i] != ids[j] for i in range(len(ids)) for j in range(i + 1, len(ids)))
    assert [{key: row[key] for key in ("date", "category", "amount", "note")} for row in rows] == [{"date": "2026-02-05", "category": "travel", "amount": "3.00", "note": "bus"}, {"date": "2026-02-03", "category": "food", "amount": "12.50", "note": "lunch"}, {"date": "2026-02-04", "category": "food", "amount": "2.00", "note": "snack"}]
    summary = json.loads(run("summary").stdout)
    assert summary == {"food": "14.50", "travel": "3.00"}
    assert list(summary) == ["food", "travel"]
    before = p.read_bytes()
    for args in [("add", "2026-02-30", "food", "1", "bad"), ("add", "2026-02-05", "", "1", "bad"), ("add", "2026-02-05", "food", "0", "bad"), ("add", "2026-02-05", "food", "1.234", "bad")]:
        r = run(*args); assert r.returncode == 2 and r.stderr and p.read_bytes() == before
