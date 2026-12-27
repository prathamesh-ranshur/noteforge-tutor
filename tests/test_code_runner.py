"""Tests for sandboxed Python code runner: passing solutions, blocked imports, and timeouts."""

from __future__ import annotations

import unittest
from pathlib import Path

from app.code_runner import load_problems, run_code_sandboxed

PROBLEMS_DIR = Path(__file__).resolve().parent.parent / "problems"


class TestCodeRunner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.problems = load_problems(PROBLEMS_DIR)

    def test_easy_two_sum_passes_hidden_tests(self) -> None:
        solution = """
def two_sum(nums: list[int], target: int) -> list[int]:
    seen = {}
    for i, num in enumerate(nums):
        need = target - num
        if need in seen:
            return [seen[need], i]
        seen[num] = i
    return []
"""
        res = run_code_sandboxed(self.problems["easy_two_sum"], solution, mode="submit")
        self.assertTrue(res.all_passed)
        self.assertEqual(res.passed_count, 4)

    def test_medium_count_primes_passes_hidden_tests(self) -> None:
        solution = """
def count_primes(n: int) -> int:
    if n <= 2:
        return 0
    is_prime = [True] * n
    is_prime[0] = is_prime[1] = False
    p = 2
    while p * p < n:
        if is_prime[p]:
            for multiple in range(p * p, n, p):
                is_prime[multiple] = False
        p += 1
    return sum(is_prime)
"""
        res = run_code_sandboxed(self.problems["medium_count_primes"], solution, mode="submit")
        self.assertTrue(res.all_passed)
        self.assertEqual(res.passed_count, 4)

    def test_blocks_dangerous_imports(self) -> None:
        malicious = """
import os
def two_sum(nums: list[int], target: int) -> list[int]:
    return [len(os.getcwd()), 0]
"""
        res = run_code_sandboxed(self.problems["easy_two_sum"], malicious, mode="samples")
        self.assertFalse(res.all_passed)
        self.assertIsNotNone(res.blocked_reason)
        self.assertIn("os", res.blocked_reason or "")

    def test_enforces_hard_timeout(self) -> None:
        infinite = """
def two_sum(nums: list[int], target: int) -> list[int]:
    while True:
        pass
"""
        res = run_code_sandboxed(self.problems["easy_two_sum"], infinite, mode="samples", timeout_sec=0.5)
        self.assertFalse(res.all_passed)
        self.assertTrue(res.timed_out)


if __name__ == "__main__":
    unittest.main()
