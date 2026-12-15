"""Execution-based diagnosis of Python mistakes.

The learner's code is run (only through backend/sandbox.py), and what actually happened, the exception type, the
line, and the output compared with the expected output, is combined with a few facts read from the code's syntax
tree to name the misconception behind it. The run is the evidence: a model never guesses what the code would do.

Concept ids match the mastery model (practice_lab.CONCEPT_NAMES) where one exists, so a diagnosis feeds BKT.
"""

from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional

CONCEPTS = {
    "py_base_case": "Recursion: the base case is missing or never reached",
    "py_index_bounds": "Indexing past the end of a list (often len(x) or i + 1 on the last item)",
    "py_mutable_default": "A mutable default argument is shared between calls",
    "py_missing_return": "The function does not return its result (it returns None)",
    "py_undefined_name": "A name is used before it is defined, or is misspelt",
    "py_type_mix": "Mixing types an operation cannot combine (for example str + int)",
    "py_key_missing": "Looking up a dictionary key that is not there",
    "py_zero_division": "Dividing by a value that can be zero",
    "py_syntax": "The code is not valid Python",
    "py_wrong_output": "The code runs but computes the wrong result",
}


def _tree(code: str) -> Optional[ast.AST]:
    try:
        return ast.parse(code)
    except (SyntaxError, ValueError):
        return None


def _functions(tree: ast.AST) -> List[ast.FunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def mutable_defaults(tree: ast.AST) -> List[str]:
    """Names of functions with a list, dict or set literal (or list()/dict()/set() call) as a default."""
    out = []
    for fn in _functions(tree):
        for default in fn.args.defaults + [d for d in fn.args.kw_defaults if d is not None]:
            literal = isinstance(default, (ast.List, ast.Dict, ast.Set))
            call = isinstance(default, ast.Call) and isinstance(default.func, ast.Name) and default.func.id in {"list", "dict", "set"}
            if literal or call:
                out.append(fn.name)
                break
    return out


def recursive_without_base_case(tree: ast.AST) -> List[str]:
    """Functions that call themselves but have no `if` that returns (or ends the function) before the call."""
    out = []
    for fn in _functions(tree):
        calls_self = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == fn.name
                         for n in ast.walk(fn))
        has_guard = any(isinstance(n, ast.If) and any(isinstance(m, (ast.Return, ast.Raise)) for m in ast.walk(n))
                        for n in fn.body)
        if calls_self and not has_guard:
            out.append(fn.name)
    return out


def functions_without_return(tree: ast.AST) -> List[str]:
    return [fn.name for fn in _functions(tree)
            if not any(isinstance(n, ast.Return) and n.value is not None for n in ast.walk(fn))]


def diagnose(code: str, run: Optional[Dict[str, Any]], expected: Optional[str] = None,
             hint_concept: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """``{"concept", "title", "evidence"}`` for what went wrong, or None when the run matched (or nothing is known).

    ``run`` is the sandbox result for the code (with any tests appended). ``expected`` is the expected output when
    there is one. ``hint_concept`` is the concept a practice task targets; it is used only when the run itself
    points nowhere more specific.
    """
    if run is None:
        return None
    tree = _tree(code)
    produced = (run.get("stdout") or "").strip()

    def found(concept: str, evidence: str) -> Dict[str, Any]:
        return {"concept": concept, "title": CONCEPTS[concept], "evidence": evidence}

    if not run.get("success"):
        etype, msg, line = run.get("error_type") or "", run.get("error_message") or "", run.get("line")
        where = f" on line {line}" if line else ""
        if etype in {"SyntaxError", "IndentationError", "TabError"} or tree is None:
            return found("py_syntax", f"Python could not read the code{where}: {msg}")
        if etype == "RecursionError" or (etype == "TimeoutError" and tree is not None and recursive_without_base_case(tree)):
            names = recursive_without_base_case(tree) if tree is not None else []
            detail = f" {', '.join(names)} calls itself with no `if ... return` before the call." if names else ""
            return found("py_base_case", f"The run hit {etype}: the recursion never stopped.{detail}")
        if etype == "IndexError":
            return found("py_index_bounds", f"The run raised IndexError{where} ({msg}): an index reached past the end.")
        if etype == "KeyError":
            return found("py_key_missing", f"The run raised KeyError{where}: key {msg} is not in the dictionary.")
        if etype in {"NameError", "UnboundLocalError"}:
            return found("py_undefined_name", f"The run raised {etype}{where}: {msg}")
        if etype == "ZeroDivisionError":
            return found("py_zero_division", f"The run divided by zero{where}.")
        if etype == "TypeError" and "NoneType" in msg and tree is not None and functions_without_return(tree):
            names = ", ".join(functions_without_return(tree))
            return found("py_missing_return", f"The run used None{where} ({msg}); {names} never returns a value.")
        if etype == "TypeError":
            return found("py_type_mix", f"The run raised TypeError{where}: {msg}")
        if hint_concept in CONCEPTS:
            return found(hint_concept, f"The run raised {etype}{where}: {msg}")
        return None

    if expected is None or produced == expected.strip():
        return None
    # It ran, but the output is wrong: use the code's shape to say why.
    if tree is not None and mutable_defaults(tree):
        names = ", ".join(mutable_defaults(tree))
        return found("py_mutable_default", f"The output differs from the expected one, and {names} uses a list or "
                                           "dict as a default value, which every call shares.")
    if "None" in produced.split() and tree is not None and functions_without_return(tree):
        names = ", ".join(functions_without_return(tree))
        return found("py_missing_return", f"The output shows None where a value was expected; {names} never returns.")
    if hint_concept in CONCEPTS:
        return found(hint_concept, "The code runs, but its output differs from the expected output.")
    return found("py_wrong_output", "The code runs, but its output differs from the expected output.")
