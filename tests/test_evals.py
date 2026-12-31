"""Runs the offline evals as a quality gate."""

import unittest

from evals.run import run_offline


class TestOfflineEvals(unittest.TestCase):
    def test_every_suite_meets_its_threshold(self) -> None:
        for result in run_offline():
            with self.subTest(result.name):
                self.assertTrue(result.ok, f"{result.score:.0%} < {result.threshold:.0%}: {result.failures}")


if __name__ == "__main__":
    unittest.main()
