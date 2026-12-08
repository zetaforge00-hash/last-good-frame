"""Integration checks for the reducer. Set REPLAY to the compiled runner path."""
import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bench import headline, healthy, replay_events, seeded
from isolate import first_failure, isolate, valid_subsequence


class IsolateTest(unittest.TestCase):
    def setUp(self):
        self.command = [os.environ.get("REPLAY", "./replay")]
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "case"

    def verify_case(self, scenario, policy, folder):
        lines = scenario.script().splitlines()
        original = replay_events(self.command, scenario.script(), policy, "full")
        original_failure = first_failure(lines, original)
        answer = isolate(self.command, lines, policy, folder)
        if original_failure is None:
            self.assertIsNone(answer)
            self.assertFalse(folder.exists())
            return
        failure = original_failure[1]
        self.assertEqual(answer[0], failure)
        reduced = (folder / "case.txt").read_text().splitlines()
        with (folder / "decisions.csv").open(newline="") as f:
            captured = list(csv.DictReader(f))
        self.assertEqual(first_failure(reduced, captured[:len(reduced)])[1], failure)
        self.assertEqual(captured[-1]["released"], "0")
        for i in range(len(reduced)):
            shorter = reduced[:i] + reduced[i+1:]
            if not shorter or not valid_subsequence(shorter):
                continue
            rows = replay_events(self.command, "\n".join(shorter)+"\n", policy, "one deletion")
            hit = first_failure(shorter, rows)
            self.assertTrue(hit is None or hit[1] != failure)
        return len(reduced)

    def test_late_result(self):
        self.assertEqual(self.verify_case(headline(), "latest", self.folder), 5)

    def test_reused_id(self):
        self.assertEqual(self.verify_case(headline(), "id", self.folder), 6)

    def test_clean_batch(self):
        self.verify_case(healthy(), "latest", self.folder)

    def test_unseen_scenarios(self):
        hits = {"latest": 0, "id": 0}
        for seed in range(930000, 930040):
            for policy in hits:
                with self.subTest(seed=seed, policy=policy):
                    case = self.verify_case(seeded(seed), policy, self.folder/f"{seed}-{policy}")
                    if case:
                        hits[policy] += 1
        self.assertTrue(all(hits.values()))
        print(f"40 unseen scripts, 80 comparisons, reproduced failures: {hits}")


if __name__ == "__main__":
    unittest.main()
