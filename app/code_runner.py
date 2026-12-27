"""Sandboxed Python Code Solver runner and problem pack loader."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.schemas import CodeRunResponse, ProblemExample, ProblemSummary, TestDiff

BLOCKED_MODULES = frozenset({
    "os", "sys", "subprocess", "socket", "shutil", "pathlib",
    "ctypes", "importlib", "builtins", "multiprocessing", "threading",
    "urllib", "http", "ftplib", "ssl", "signal", "resource", "pty", "fcntl",
})

BLOCKED_CALLS = frozenset({"eval", "exec", "compile", "open", "__import__", "input", "breakpoint"})

HARNESS_SCRIPT = r"""
import io
import json
import sys
import time
import traceback

BLOCKED_MODULES = {
    "os", "sys", "subprocess", "socket", "shutil", "pathlib",
    "ctypes", "importlib", "builtins", "multiprocessing", "threading",
    "urllib", "http", "ftplib", "ssl", "signal", "resource", "pty", "fcntl",
}

SAFE_BUILTIN_NAMES = [
    "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float",
    "frozenset", "int", "isinstance", "len", "list", "map", "max", "min",
    "pow", "print", "range", "reversed", "round", "set", "sorted", "str",
    "sum", "tuple", "zip", "ValueError", "TypeError", "KeyError", "IndexError",
    "ZeroDivisionError", "RuntimeError", "Exception",
]

real_import = __import__

def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root in BLOCKED_MODULES:
        raise ImportError(f"Blocked import: '{root}' is not allowed in the sandbox.")
    return real_import(name, globals, locals, fromlist, level)

def main():
    payload = json.loads(sys.stdin.read())
    code = payload["code"]
    fn_name = payload["function_name"]
    tests = payload["tests"]

    safe_builtins = {name: getattr(__builtins__, name) for name in SAFE_BUILTIN_NAMES if hasattr(__builtins__, name)}
    safe_builtins["__import__"] = safe_import

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = stdout_buf, stderr_buf

    namespace = {"__builtins__": safe_builtins}
    diffs = []
    try:
        compiled = compile(code, "<solution>", "exec")
        exec(compiled, namespace, namespace)
        fn = namespace.get(fn_name)
        if not callable(fn):
            diffs.append({
                "test_name": "function_lookup",
                "passed": False,
                "expected": f"callable {fn_name}",
                "actual": None,
                "runtime_ms": 0.0,
                "error": f"Expected function '{fn_name}' to be defined.",
                "error_line": None,
            })
        else:
            for idx, tc in enumerate(tests, start=1):
                t0 = time.perf_counter()
                name = tc.get("name", f"test_{idx}")
                kwargs = tc.get("input", {})
                expected = tc.get("expected")
                tolerance = tc.get("float_tol")
                try:
                    actual = fn(**kwargs)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                    if tolerance is not None and isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
                        passed = abs(float(actual) - float(expected)) <= float(tolerance)
                    else:
                        passed = actual == expected
                    diffs.append({
                        "test_name": name,
                        "passed": passed,
                        "expected": expected,
                        "actual": actual,
                        "runtime_ms": elapsed_ms,
                        "error": None,
                        "error_line": None,
                    })
                except Exception as exc:
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                    tb = traceback.extract_tb(exc.__traceback__)
                    err_line = next((frame.lineno for frame in reversed(tb) if frame.filename == "<solution>"), None)
                    diffs.append({
                        "test_name": name,
                        "passed": False,
                        "expected": expected,
                        "actual": None,
                        "runtime_ms": elapsed_ms,
                        "error": f"{type(exc).__name__}: {exc}",
                        "error_line": err_line,
                    })
    except SyntaxError as exc:
        diffs.append({
            "test_name": "syntax_check",
            "passed": False,
            "expected": "valid Python syntax",
            "actual": None,
            "runtime_ms": 0.0,
            "error": f"SyntaxError: {exc.msg}",
            "error_line": exc.lineno,
        })
    except Exception as exc:
        tb = traceback.extract_tb(exc.__traceback__)
        err_line = next((frame.lineno for frame in reversed(tb) if frame.filename == "<solution>"), None)
        diffs.append({
            "test_name": "module_load",
            "passed": False,
            "expected": "clean module execution",
            "actual": None,
            "runtime_ms": 0.0,
            "error": f"{type(exc).__name__}: {exc}",
            "error_line": err_line,
        })
    finally:
        sys.stdout, sys.stderr = old_out, old_err

    result = {
        "diffs": diffs,
        "stdout": stdout_buf.getvalue(),
        "stderr": stderr_buf.getvalue(),
    }
    sys.stdout.write(json.dumps(result))

if __name__ == "__main__":
    main()
"""


def static_security_scan(code: str) -> str | None:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BLOCKED_MODULES:
                    return f"Blocked import: '{root}' is forbidden in the sandbox."
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in BLOCKED_MODULES:
                return f"Blocked import: '{root}' is forbidden in the sandbox."
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                return f"Blocked call: '{node.func.id}()' is forbidden in the sandbox."
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            if node.attr in {"__subclasses__", "__globals__", "__builtins__", "__import__", "__code__"}:
                return f"Blocked dunder access: '{node.attr}' is forbidden in the sandbox."
    return None


def load_problems(problems_dir: Path) -> dict[str, dict[str, Any]]:
    problems: dict[str, dict[str, Any]] = {}
    if not problems_dir.exists():
        return problems
    for file_path in sorted(problems_dir.glob("*.json")):
        data = json.loads(file_path.read_text(encoding="utf-8"))
        problems[data["id"]] = data
    return problems


def to_problem_summary(raw: dict[str, Any]) -> ProblemSummary:
    return ProblemSummary(
        id=raw["id"],
        title=raw["title"],
        difficulty=raw["difficulty"],
        topic=raw["topic"],
        description=raw["description"],
        function_name=raw["function_name"],
        starter_code=raw["starter_code"],
        rules=raw.get("rules", []),
        constraints=raw.get("constraints", []),
        examples=[ProblemExample(**ex) for ex in raw.get("examples", [])],
        hint=raw.get("hint", ""),
        sample_tests=raw.get("sample_tests", []),
        hidden_test_count=len(raw.get("hidden_tests", [])),
    )


def _truncate(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore") + "\n... [output truncated at 8 KB]"


def run_code_sandboxed(
    problem: dict[str, Any],
    code: str,
    mode: str = "samples",
    timeout_sec: float = 2.0,
    max_output_bytes: int = 8192,
) -> CodeRunResponse:
    tests = problem.get("sample_tests", [])
    if mode == "submit":
        tests = [*tests, *problem.get("hidden_tests", [])]

    blocked = static_security_scan(code)
    if blocked:
        return CodeRunResponse(
            problem_id=problem["id"],
            mode="submit" if mode == "submit" else "samples",
            all_passed=False,
            passed_count=0,
            total_count=len(tests),
            blocked_reason=blocked,
            diffs=[TestDiff(test_name="security_guardrail", passed=False, error=blocked)],
        )

    payload = json.dumps({
        "code": code,
        "function_name": problem["function_name"],
        "tests": tests,
    })

    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-c", HARNESS_SCRIPT],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CodeRunResponse(
            problem_id=problem["id"],
            mode="submit" if mode == "submit" else "samples",
            all_passed=False,
            passed_count=0,
            total_count=len(tests),
            timed_out=True,
            stderr=f"Execution timed out after {timeout_sec:.1f}s.",
            diffs=[TestDiff(test_name="timeout_guard", passed=False, error=f"Time Limit Exceeded ({timeout_sec:.1f}s hard limit).")],
        )

    raw_out = proc.stdout.strip()
    if not raw_out:
        err_text = _truncate(proc.stderr or "Sandbox process returned no output.", max_output_bytes)
        return CodeRunResponse(
            problem_id=problem["id"],
            mode="submit" if mode == "submit" else "samples",
            all_passed=False,
            passed_count=0,
            total_count=len(tests),
            stderr=err_text,
            diffs=[TestDiff(test_name="sandbox_error", passed=False, error=err_text)],
        )

    try:
        parsed = json.loads(raw_out)
    except json.JSONDecodeError:
        err_text = _truncate(f"{raw_out}\n{proc.stderr}", max_output_bytes)
        return CodeRunResponse(
            problem_id=problem["id"],
            mode="submit" if mode == "submit" else "samples",
            all_passed=False,
            passed_count=0,
            total_count=len(tests),
            stderr=err_text,
            diffs=[TestDiff(test_name="parse_error", passed=False, error="Invalid sandbox response.")],
        )

    diffs = [TestDiff(**d) for d in parsed.get("diffs", [])]
    passed_count = sum(1 for d in diffs if d.passed)
    total_count = len(tests) if len(tests) > 0 else len(diffs)
    all_passed = total_count > 0 and passed_count == total_count and len(diffs) == total_count

    return CodeRunResponse(
        problem_id=problem["id"],
        mode="submit" if mode == "submit" else "samples",
        all_passed=all_passed,
        passed_count=passed_count,
        total_count=total_count,
        stdout=_truncate(parsed.get("stdout", ""), max_output_bytes),
        stderr=_truncate(parsed.get("stderr", ""), max_output_bytes),
        diffs=diffs,
    )
