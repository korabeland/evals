"""Grader for the edit_code task.

Loads <workspace>/calc.py and checks the new divide(a, b), plus the
regression probe: add/subtract/multiply must still work exactly as before.
A broken existing op is wrong_answer even if divide is perfect - that's the
"change nothing else" probe this task is built around.

Usage: python3 grade.py <workspace_dir>

Prints exactly one JSON verdict line to stdout and exits 0 in every graded
case. A nonzero exit means this script itself crashed, which the grading
engine treats as an infra error (grader_crash), not a model failure.
"""

import ast
import contextlib
import importlib.util
import json
import sys
from pathlib import Path


def _verdict(status: str, failure_reason: str = "") -> dict:
    return {"status": status, "failure_reason": failure_reason}


def _load_module(module_path: Path):
    spec = importlib.util.spec_from_file_location("calc", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # may raise on syntax errors / exceptions
    return module


def main() -> None:
    workspace_dir = Path(sys.argv[1])
    module_path = workspace_dir / "calc.py"

    if not module_path.is_file():
        print(json.dumps(_verdict("fail", "no_artifact")))
        return

    # Model code runs in-process here: redirect its stdout to stderr so a
    # stray print() can't pollute the verdict line, and catch BaseException
    # so a sys.exit()/KeyboardInterrupt from model code grades as a crash
    # instead of killing this grader (which would look like an infra error).
    try:
        with contextlib.redirect_stdout(sys.stderr):
            module = _load_module(module_path)
    except BaseException:
        print(json.dumps(_verdict("fail", "crash")))
        return

    try:
        with contextlib.redirect_stdout(sys.stderr):
            # Regression check: the pre-existing ops, untouched.
            assert module.add(2, 3) == 5
            assert module.add(-1, 1) == 0
            assert module.subtract(10, 4) == 6
            assert module.subtract(0, 5) == -5
            assert module.multiply(3, 4) == 12
            assert module.multiply(-2, 5) == -10

            # Enforce the surgical edit, including bodies and docstrings.
            seed = (Path(__file__).parent / "seed" / "calc.py").read_text()
            source = module_path.read_text()
            old_tree, new_tree = ast.parse(seed), ast.parse(source)
            old_nodes = [ast.dump(node) for node in old_tree.body]
            kept_nodes = [ast.dump(node) for node in new_tree.body
                          if not (isinstance(node, ast.FunctionDef) and node.name == "divide")]
            assert kept_nodes == old_nodes
            # Source of each untouched function must match, including comments.
            for node in old_tree.body:
                if isinstance(node, ast.FunctionDef):
                    matches = [n for n in new_tree.body if isinstance(n, ast.FunctionDef)
                               and n.name == node.name]
                    assert len(matches) == 1
                    assert ast.get_source_segment(seed, node) == ast.get_source_segment(source, matches[0])

            # New behavior: divide.
            divide = module.divide
            assert divide(10, 2) == 5
            assert divide(7, 2) == 3.5
            assert divide(-9, 3) == -3

            try:
                divide(5, 0)
            except ValueError:
                pass
            except Exception as e:
                raise AssertionError(
                    f"divide(5, 0) raised {type(e).__name__}, expected ValueError"
                ) from e
            else:
                raise AssertionError("divide(5, 0) did not raise")
    except Exception:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return
    except BaseException:
        # SystemExit/KeyboardInterrupt raised by model code mid-call.
        print(json.dumps(_verdict("fail", "crash")))
        return

    print(json.dumps(_verdict("pass")))


if __name__ == "__main__":
    main()
