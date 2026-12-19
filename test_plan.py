"""Offline regression tests. No Boltex account or network."""
import json
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parent / "peerstep"
api = runpy.run_path(str(APP / "scripts" / "peerstep__plan.py"))
version = api["version"]
candidate = api["candidate"]
status = api["status"]
compare = api["compare"]


class PlanTests(unittest.TestCase):
    def test_boundaries(self):
        for spec, pin, expected in [
            ("^0.0.3", "0.0.4", "Conflict"),
            ("^0.2", "0.2.9", "Fits"),
            ("~1.2.3", "1.3.0", "Conflict"),
            ("1.2 - 2", "2.9.1", "Fits"),
            (">1.2", "1.2.9", "Conflict"),
            ("^20.19.0 || >=22.12.0", "22.11.0", "Conflict"),
            (">=18 <19 || 22.x", "22.0.0", "Fits"),
            ("^1.0.0-beta", "1.0.0", "Review"),
            ("workspace:*", "1.0.0", "Review"),
            (None, "1.0.0", "Review"),
        ]:
            with self.subTest(spec=spec):
                self.assertEqual(status((spec, False), pin), expected)

    def test_overlap_preferred_over_lower_target(self):
        self.assertEqual(candidate(("^2 || ^5", False), ("^3 || ^5", False), "2.0.0"), ("5.0.0", True))

    def test_no_silent_downgrade(self):
        self.assertEqual(candidate(("*", False), ("^1", False), "2.0.0"), (None, None))

    def test_optional_if_supplied(self):
        self.assertEqual(status(("^3", True), None), "Optional")
        self.assertEqual(status(("^3", True), "2.0.0"), "Conflict")
        self.assertEqual(status(("^3", False), None), "Check pin")

    def test_arbitrary_proposal(self):
        docs = [{"engines": {"node": ">=18"}, "peerDependencies": {"alpha": "^4"}},
                {"engines": {"node": ">=22"}, "peerDependencies": {"alpha": "^5"}}]
        rows = compare("plan", "demo 1.0.0 2.0.0 20.0.0 alpha=4.0.1".split(), docs, "offline")
        self.assertEqual(rows[1]["pin"], "22.0.0 / alpha=5.0.0")
        self.assertEqual(rows[1]["nav"]["view"], "plan")
        self.assertEqual({r["order"] for r in rows if r.get("item")}, {"First", "Together"})

    def test_unknown_and_unsafe_metadata(self):
        docs = [{}, {"engines": {"node": "{{untrusted}}"}}]
        rows = compare("plan", ["react"], docs, "offline")
        self.assertNotIn("{{", json.dumps(rows))
        self.assertIn("Review pins", rows[0]["title"])

    def test_target_deprecation(self):
        rows = compare("plan", ["vite"], [{}, {"deprecated": "old"}], "offline")
        self.assertIn("Deprecated", rows[0]["title"])

    def test_scoped_and_long_inputs(self):
        words = "@org/example 1.0.0 2.0.0 20.0.0 @org/util=1.0.0".split()
        token = api["nav_token"](words)
        self.assertRegex(token, r"^[A-Za-z0-9_.-]{1,64}$")
        self.assertIsNone(api["nav_token"](words + ["x" * 62]))

    def test_real_snapshots_round_trip(self):
        with patch.dict(os.environ, {"BOLT_APP_FIXTURE": "1"}):
            for key in ("vite", "react"):
                first = api["run"](["plan", key])
                trial = api["run"](["plan", first[1]["nav"]["arg"]])
                self.assertIn("0 conflicts", trial[0]["subtitle"])
                self.assertIn("Sample data", trial[0]["title"])

    def test_partial_or_failed_request_cannot_pass(self):
        with patch.dict(os.environ, {"BOLT_APP_FIXTURE": "0"}), patch.object(
                api["http"].client, "HTTPSConnection", side_effect=TimeoutError):
            self.assertEqual(api["main"](["plan", "react"])[0]["result"], "No verdict")


if __name__ == "__main__":
    unittest.main()
