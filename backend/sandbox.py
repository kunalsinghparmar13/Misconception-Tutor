"""
Process-isolated execution of untrusted student Python snippets.

Defence in depth, outermost first:
  1. A static check (``check_source``) rejects code before it runs: any name or attribute that starts with
     an underscore (``__class__``, ``__subclasses__``, ``__globals__``, ``_io``...), string literals that
     contain a double underscore, and calls to introspection builtins. This closes the classic
     ``().__class__.__base__.__subclasses__()`` escape that reaches the real builtins. (``str.format`` can
     still walk attributes, but it only yields text about the child's own objects, and the child holds no
     secrets.)
  2. The snippet runs in a separate interpreter (``python -I``) with an empty environment, a throwaway
     working directory, CPU / memory / file-size / process-count limits and a hard wall-clock timeout.
  3. Inside the child, after the allowed modules are imported, a CPython audit hook (PEP 578, which cannot
     be removed once installed) refuses file opens, new imports, process creation, sockets, ctypes and
     further compile/exec. Reading the server's files or ``/proc/<pid>/environ`` therefore fails even if
     the static check were bypassed.
  4. The parent marks itself non-dumpable (Linux ``PR_SET_DUMPABLE``), so a same-user process cannot read
     its ``/proc/<pid>/environ`` or memory.

For a public deployment, also run the app in a container with no outbound network (see SECURITY.md).
"""

from __future__ import annotations

import ast
import os
import re
import signal
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Tuple

WALL_TIMEOUT_SECONDS = 3
MAX_OUTPUT_BYTES = 4000

_BOOTSTRAP = r'''
import builtins
import sys

try:
    import resource
    for _name, _soft, _hard in (
        ("RLIMIT_CPU", 2, 3),
        ("RLIMIT_AS", 256 * 1024 * 1024, 256 * 1024 * 1024),
        ("RLIMIT_FSIZE", 1024 * 1024, 1024 * 1024),
        ("RLIMIT_NPROC", 0, 0),
    ):
        try:
            resource.setrlimit(getattr(resource, _name), (_soft, _hard))
        except (ValueError, OSError, AttributeError):
            pass
except ImportError:
    pass

_ALLOWED = {
    "math", "random", "statistics", "itertools", "functools", "collections",
    "string", "re", "json", "datetime", "fractions", "decimal", "typing",
    "dataclasses", "operator",
}
_INTERNAL = {"_strptime"}  # imported by the stdlib on a learner's behalf (datetime.strptime)
_real_import = builtins.__import__

_source = sys.stdin.read()
_code = compile(_source, "<student_code>", "exec")

import traceback as _traceback  # loaded before the audit hook, used to report errors below

for _mod in sorted(_ALLOWED | _INTERNAL):  # import everything allowed now; the audit hook below forbids new imports
    try:
        _real_import(_mod)
    except ImportError:
        pass

_BLOCKED_EVENTS = ("open", "os.", "subprocess.", "socket.", "ctypes.", "shutil.", "glob.", "pty.", "fcntl.",
                   "msvcrt.", "winreg.", "webbrowser.", "urllib.", "http.", "ftplib.", "smtplib.", "import",
                   "sys.settrace", "sys.setprofile", "sys.addaudithook", "builtins.input", "marshal.", "pickle.", "resource.", "signal.", "mmap.")


def _audit(event, args):
    for prefix in _BLOCKED_EVENTS:
        if event == prefix or (prefix.endswith(".") and event.startswith(prefix)):
            raise PermissionError("'%s' is not allowed in the sandbox" % event)


sys.addaudithook(_audit)


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and (name.split(".")[0] in _ALLOWED or name in _INTERNAL):
        return _real_import(name, globals, locals, fromlist, level)
    raise ImportError("import of '%s' is not allowed in the sandbox" % name)


_BLOCKED = {
    "eval", "exec", "open", "input", "compile", "breakpoint", "quit", "exit", "help", "memoryview",
    "getattr", "setattr", "delattr", "vars", "globals", "locals", "dir", "type", "object", "super",
    "classmethod", "staticmethod", "property",
}
_safe = {k: getattr(builtins, k) for k in dir(builtins) if k not in _BLOCKED and not k.startswith("_")}
_safe["__import__"] = _guarded_import
_safe["__build_class__"] = builtins.__build_class__  # needed by `class` statements

try:
    exec(_code, {"__builtins__": _safe, "__name__": "__main__"})
except BaseException as _exc:  # report it ourselves: the default printer would try to open files
    _line = 1
    for _frame, _lineno in _traceback.walk_tb(_exc.__traceback__):
        if _frame.f_code.co_filename == "<student_code>":
            _line = _lineno
    try:
        _msg = str(_exc)
    except BaseException:
        _msg = ""
    sys.stdout.flush()
    _name = _exc.__class__.__name__
    sys.stderr.write('File "<student_code>", line %d\n%s\n' % (_line, ("%s: %s" % (_name, _msg)) if _msg else _name))
    sys.stderr.flush()
    sys.exit(1)
'''

# Builtins whose only use in a snippet is introspection or reaching other objects' internals.
FORBIDDEN_NAMES = frozenset({
    "eval", "exec", "compile", "open", "input", "breakpoint", "getattr", "setattr", "delattr", "vars",
    "globals", "locals", "dir", "type", "object", "super", "memoryview", "help", "exit", "quit",
})


# Attributes that reach interpreter internals (frames, code objects, tracebacks): from a frame, f_back and
# f_globals lead to the sandbox's own globals and the real builtins.
FORBIDDEN_ATTRS = frozenset({
    "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code", "ag_await",
    "f_back", "f_globals", "f_builtins", "f_locals", "f_code", "f_trace", "tb_frame", "tb_next", "func_globals",
    "mro", "format_map", "Formatter", "get_field", "vformat", "get_value",  # string.Formatter walks attributes
})


# A str.format / format_map field that walks to a private or interpreter attribute: {0._x}, {g.gi_frame},
# {0.f_globals}, {t.tb_frame}, {c.co_code}, {x.mro}.
_FORMAT_WALK = re.compile(r"\{[^{}]*\.\s*(?:_|gi_|cr_|ag_|f_|tb_|co_|mro\b|func_)")


def check_source(code: str) -> Optional[Tuple[str, int]]:
    """``(message, line)`` if ``code`` uses something the sandbox forbids, else ``None``.

    Syntax errors are left for the interpreter, so learners still get Python's own message.
    """
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 1)
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRS
                                                or node.attr.startswith("co_")):
            return f"Accessing '{node.attr}' is not allowed in the practice sandbox.", line
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in FORBIDDEN_NAMES):
            return f"Using '{node.id}' is not allowed in the practice sandbox.", line
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name.startswith("__"):
            return f"Defining '{node.name}' is not allowed in the practice sandbox.", line
        if isinstance(node, ast.arg) and node.arg.startswith("__"):
            return f"The name '{node.arg}' is not allowed in the practice sandbox.", line
        if isinstance(node, ast.alias) and (node.name.startswith("_") or node.name in FORBIDDEN_ATTRS
                                            or (node.asname or "").startswith("__")):
            return f"Importing '{node.name}' is not allowed in the practice sandbox.", line
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            text = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            if "__" in text:
                return "Strings containing '__' are not allowed in the practice sandbox.", line
            if _FORMAT_WALK.search(text):  # "{0.gi_frame.f_globals}".format(gen) walks attributes without an AST node
                return "Format fields that read private or interpreter attributes are not allowed.", line
        if isinstance(node, (ast.Global, ast.Nonlocal)) and any(n.startswith("__") for n in node.names):
            return "That name is not allowed in the practice sandbox.", line
    return None


def _make_parent_undumpable() -> None:
    """Stop same-user processes (including sandbox children) reading this process's environ or memory."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 4
    except (OSError, AttributeError):
        pass


_make_parent_undumpable()

_LINE_RE = re.compile(r'File "<student_code>", line (\d+)')


def _failure(error_type: str, message: str, stdout: str, line: int = 1) -> Dict[str, Any]:
    return {
        "success": False,
        "error_type": error_type,
        "error_message": message,
        "line": line,
        "stdout": stdout,
    }


def run_student_code(code: str) -> Dict[str, Any]:
    """Run `code` in an isolated child process and return a result dict.

    Success:  {"success": True, "stdout": str, "globals": {}}
    Failure:  {"success": False, "error_type": str, "error_message": str,
               "line": int, "stdout": str}
    """
    blocked = check_source(code)
    if blocked:
        return _failure("SandboxViolation", blocked[0], "", blocked[1])

    env: Dict[str, str] = {}
    if os.name == "nt":  # Python will not start on Windows without this
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")

    timed_out = False
    with tempfile.TemporaryDirectory() as workdir, \
            tempfile.TemporaryFile() as out_file, \
            tempfile.TemporaryFile() as err_file:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _BOOTSTRAP],
                input=code.encode("utf-8"),
                stdout=out_file,
                stderr=err_file,
                cwd=workdir,
                env=env,
                timeout=WALL_TIMEOUT_SECONDS,
                check=False,
            )
            returncode = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            returncode = -1

        out_file.seek(0)
        err_file.seek(0)
        stdout = out_file.read(MAX_OUTPUT_BYTES).decode("utf-8", errors="replace")
        stderr = err_file.read(MAX_OUTPUT_BYTES * 4).decode("utf-8", errors="replace")

    timeout_msg = (
        f"Your code ran for more than {WALL_TIMEOUT_SECONDS} seconds. "
        "Look for an infinite loop or a very slow calculation."
    )
    if timed_out:
        return _failure("TimeoutError", timeout_msg, stdout)

    if returncode == 0:
        return {"success": True, "stdout": stdout, "globals": {}}

    if returncode < 0:
        sig = -returncode
        if sig == getattr(signal, "SIGXCPU", -999):
            return _failure("TimeoutError", timeout_msg, stdout)
        if sig == getattr(signal, "SIGXFSZ", -999):
            return _failure("OutputLimitExceeded", "Your code produced too much output.", stdout)
        return _failure("ResourceLimitExceeded", "Your code used more resources than allowed.", stdout)

    lines = [ln for ln in stderr.strip().splitlines() if ln.strip()]
    last = lines[-1] if lines else "RuntimeError: execution failed"
    error_type, _, message = last.partition(": ")
    if error_type == "OSError" and "too large" in message.lower():
        return _failure("OutputLimitExceeded", "Your code produced too much output.", stdout)
    found = _LINE_RE.findall(stderr)
    line = int(found[-1]) if found else 1
    return _failure(error_type.strip(), message.strip(), stdout, line)
