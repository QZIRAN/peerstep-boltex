"""Exercise the actual script command against public npm. No Boltex GUI claim."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

SCRIPT = Path(__file__).resolve().parent / "peerstep" / "scripts" / "peerstep__plan.py"


def call(query):
    args = query.split()
    args += ["none"] * (7 - len(args))
    start = time.monotonic()
    proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args,
                           str(SCRIPT.with_name("peerstep__bolt_app_kit.py"))],
                          env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
                          stdout=subprocess.PIPE, check=True, timeout=18)
    rows = json.loads(proc.stdout)
    if not rows or not all(" UTC" in r["source"] for r in rows):
        raise AssertionError(rows[0]["subtitle"] if rows else "Empty response")
    print(query, round(time.monotonic() - start, 2), "s", rows[0]["source"])
    for row in rows:
        if row.get("item") and row["result"] != "Optional":
            print(" ", row["item"], row["pin"], row["prior"], "->", row["result"], "/", row["order"])
    return rows


def expect(rows, key, result, order):
    row = next(r for r in rows if r.get("item") == key)
    assert (row["result"], row["order"]) == (result, order), row
    return row


def drill(row):
    return call(row["nav"]["view"] + " " + row["nav"]["arg"])


if __name__ == "__main__":
    start = time.monotonic()
    vite = call("plan vite 6.3.5 7.0.0 20.18.0 sass=1.68.0")
    assert "20.19.0" in expect(vite, "Node", "Conflict", "First")["next_step"]
    assert "1.70.0" in expect(vite, "sass", "Conflict", "First")["next_step"]
    expect(drill(vite[0]), "Node", "Conflict", "First")
    repaired = drill(vite[1])
    expect(repaired, "Node", "Fits", "Keep")
    expect(repaired, "sass", "Fits", "Keep")
    react = call("plan react-dom 18.3.1 19.0.0 22.14.0 react=18.3.1")
    expect(react, "react", "Conflict", "Together")
    expect(drill(react[1]), "react", "Fits", "Together")
    expect(call("plan plugin"), "vite", "Fits", "Keep")
    print("Live script checks passed in", round(time.monotonic() - start, 2), "seconds")
