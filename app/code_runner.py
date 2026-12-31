"""Restricted Python runner and problem pack loader.

This limits what practice code can do, but in-process restrictions on CPython are not a true security
boundary. Keep ALLOW_SERVER_CODE_EXEC=false on any public host; Pyodide runs code in the browser there.
"""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from app.schemas import CodeRunResponse, ProblemExample, ProblemSummary, TestDiff

# Only these names are importable. Modules are exposed as proxies holding just these names, because
# real stdlib modules carry references to `sys`/`os` that would undo the import restriction.
# Left out on purpose: operator.attrgetter, string.Formatter, typing.get_type_hints, functools.wraps-style
# introspection helpers, and dataclasses, all of which can reach attributes or evaluate strings.
ALLOWED_IMPORTS: dict[str, tuple[str, ...]] = {
    "__future__": ("annotations",),
    "bisect": ("bisect", "bisect_left", "bisect_right", "insort", "insort_left", "insort_right"),
    "collections": ("Counter", "OrderedDict", "defaultdict", "deque"),
    "copy": ("copy", "deepcopy"),
    "functools": ("cache", "cmp_to_key", "lru_cache", "partial", "reduce"),
    "heapq": ("heapify", "heappop", "heappush", "heappushpop", "heapreplace", "merge", "nlargest", "nsmallest"),
    "itertools": (
        "accumulate", "chain", "combinations", "combinations_with_replacement", "count", "cycle", "dropwhile",
        "groupby", "islice", "pairwise", "permutations", "product", "repeat", "starmap", "takewhile", "zip_longest",
    ),
    "json": ("dumps", "loads"),
    "math": (
        "ceil", "comb", "cos", "dist", "e", "exp", "fabs", "factorial", "floor", "fmod", "fsum", "gcd", "hypot", "inf",
        "isclose", "isfinite", "isinf", "isnan", "isqrt", "lcm", "log", "log10", "log2", "nan", "perm", "pi", "pow",
        "prod", "sin", "sqrt", "tan", "trunc",
    ),
    "operator": ("add", "and_", "eq", "floordiv", "ge", "gt", "le", "lt", "mod", "mul", "ne", "neg", "or_", "sub", "truediv", "xor"),
    "random": ("choice", "randint", "random", "randrange", "sample", "seed", "shuffle", "uniform"),
    "re": ("compile", "escape", "findall", "finditer", "fullmatch", "match", "search", "split", "sub", "IGNORECASE", "MULTILINE"),
    "statistics": ("mean", "median", "mode", "pstdev", "stdev"),
    "string": ("ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "punctuation", "whitespace"),
    "time": ("monotonic", "perf_counter", "sleep", "time"),
    "typing": (
        "Any", "Callable", "DefaultDict", "Deque", "Dict", "Generator", "Iterable", "Iterator", "List", "Literal",
        "Mapping", "Optional", "Sequence", "Set", "Tuple", "Union",
    ),
}

BLOCKED_CALLS = frozenset({
    "eval", "exec", "compile", "open", "__import__", "input", "breakpoint",
    "getattr", "setattr", "delattr", "globals", "locals", "vars", "dir", "type", "object", "help", "memoryview",
})

ALLOWED_DUNDERS = frozenset({"__init__", "__name__", "__len__", "__lt__", "__eq__", "__hash__", "__iter__", "__next__"})

# Frame, traceback, and code-object attributes that lead back to unrestricted globals.
INTROSPECTION_PREFIXES = ("gi_", "cr_", "ag_", "f_", "tb_", "co_", "func_")

HARNESS_SCRIPT = r"""
import io
import json
import sys
import time
import traceback

SAFE_BUILTIN_NAMES = [
    "abs", "all", "any", "bin", "bool", "bytes", "chr", "complex", "dict", "divmod", "enumerate", "filter", "float",
    "frozenset", "hash", "hex", "id", "int", "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min",
    "next", "oct", "ord", "pow", "print", "property", "range", "repr", "reversed", "round", "set", "slice", "sorted",
    "staticmethod", "classmethod", "str", "sum", "super", "tuple", "zip", "__build_class__",
    "ArithmeticError", "AssertionError", "AttributeError", "Exception", "IndexError", "KeyError", "LookupError",
    "NotImplementedError", "OverflowError", "RecursionError", "RuntimeError", "StopIteration", "TypeError",
    "ValueError", "ZeroDivisionError",
]


def apply_limits(cpu_seconds):
    try:
        import resource
    except ImportError:
        return  # Windows: the parent process timeout still applies.
    limits = (
        ("RLIMIT_CPU", cpu_seconds),
        ("RLIMIT_AS", 512 * 1024 * 1024),
        ("RLIMIT_FSIZE", 0),
        ("RLIMIT_CORE", 0),
    )
    for limit_name, value in limits:
        try:
            resource.setrlimit(getattr(resource, limit_name), (value, value))
        except (AttributeError, OSError, ValueError):
            pass


def build_safe_import(allowed):
    import importlib
    import types

    proxies = {}
    for module_name, names in allowed.items():
        module = importlib.import_module(module_name)
        proxy = types.ModuleType(module_name)
        for attr in names:
            if hasattr(module, attr):
                setattr(proxy, attr, getattr(module, attr))
        proxies[module_name] = proxy

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in proxies:
            raise ImportError(f"Blocked import: '{name}' is not allowed in the sandbox.")
        return proxies[name]

    return safe_import


def to_json_value(value):
    # Compare plain JSON values, so tuples match lists and a custom __eq__ cannot fake a pass.
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        return repr(value)[:500]


def main():
    payload = json.loads(sys.stdin.read())
    safe_import = build_safe_import(payload["allowed_imports"])
    apply_limits(payload["cpu_seconds"])
    code = payload["code"]
    fn_name = payload["function_name"]
    tests = payload["tests"]

    import builtins

    safe_builtins = {name: getattr(builtins, name) for name in SAFE_BUILTIN_NAMES if hasattr(builtins, name)}
    safe_builtins["__import__"] = safe_import

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = stdout_buf, stderr_buf

    namespace = {"__builtins__": safe_builtins, "__name__": "solution"}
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
                    actual = to_json_value(fn(**kwargs))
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


def _attribute_problem(name: str) -> str | None:
    is_dunder = name.startswith("__") and name.endswith("__")
    if (is_dunder and name not in ALLOWED_DUNDERS) or name.startswith(INTROSPECTION_PREFIXES):
        return f"Blocked attribute access: '{name}' is forbidden in the sandbox."
    return None


def static_security_scan(code: str) -> str | None:
    """Reject code using anything beyond the small Python subset that practice problems need."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None  # The runner reports syntax problems with line numbers.

    for node in ast.walk(tree):
        problem: str | None = None
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS:
                    return f"Blocked import: '{alias.name}' is forbidden in the sandbox."
        elif isinstance(node, ast.ImportFrom):
            module = node.module or "."
            if node.level or module not in ALLOWED_IMPORTS:
                return f"Blocked import: '{module}' is forbidden in the sandbox."
            for alias in node.names:
                if alias.name != "*" and alias.name not in ALLOWED_IMPORTS[module]:
                    return f"Blocked import: '{module}.{alias.name}' is not available in the sandbox."
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_CALLS:
                return f"Blocked name: '{node.id}' is forbidden in the sandbox."
            if node.id.startswith("__") and node.id != "__name__":
                problem = f"Blocked name: '{node.id}' is forbidden in the sandbox."
        elif isinstance(node, ast.Attribute):
            problem = _attribute_problem(node.attr)
        elif isinstance(node, ast.MatchClass):
            problem = next((p for p in map(_attribute_problem, node.kwd_attrs) if p), None)
        if problem:
            return problem
    return None


def _sandbox_env() -> dict[str, str]:
    """Give the child no application secrets. Windows needs SYSTEMROOT to start Python."""
    return {k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}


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
        "allowed_imports": ALLOWED_IMPORTS,
        "cpu_seconds": math.ceil(timeout_sec) + 1,
    })

    try:
        with tempfile.TemporaryDirectory(prefix="nf_sandbox_") as workdir:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", "-c", HARNESS_SCRIPT],
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
                env=_sandbox_env(),
                cwd=workdir,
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
