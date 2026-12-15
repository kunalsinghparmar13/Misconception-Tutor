"""Deterministic grounding and verification tools.

The model writes every explanation, answer and exercise. These tools only
(a) compute exact facts *before* generation so the prompts are grounded, and
(b) re-check the model's output *after* generation. They never write learner-facing text.
"""

from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import Any, Dict, List, Optional

PYTHON_SUBJECTS = {"python", "coding", "programming", "computer science", "cs"}

# ----------------------------------------------------------------------------- safe math

class UnsafeExpression(ValueError):
    pass


_BIN = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}


def _num(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnsafeExpression("only plain numbers are allowed")
    return Fraction(str(value)) if isinstance(value, float) else Fraction(value)


def normalize_expression(text: str, implicit_variable: Optional[str] = None) -> str:
    s = text.strip()
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("^", "**")
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    s = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "*", s) if implicit_variable is None else s
    if implicit_variable:
        v = re.escape(implicit_variable)
        s = re.sub(rf"(?<=[\d\)])\s*({v})\b", r"*\1", s)
        s = re.sub(rf"\b({v})\s*(?=\()", r"\1*", s)
    s = re.sub(r"(?<=\d)\s*(?=\()", "*", s)
    s = re.sub(r"(?<=\))\s*(?=[\d(])", "*", s)
    return s


def evaluate(expr: str, variables: Optional[Dict[str, Fraction]] = None) -> Fraction:
    """Exact rational evaluation of a small arithmetic expression (no names except variables)."""
    variables = variables or {}
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpression(f"not an arithmetic expression: {exc.msg}") from exc

    def ev(node: ast.AST) -> Fraction:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return _num(node.value)
        if isinstance(node, ast.Name):
            if node.id in variables:
                return variables[node.id]
            raise UnsafeExpression(f"unknown name {node.id!r}")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Pow):
                base, exp = ev(node.left), ev(node.right)
                if exp.denominator != 1 or abs(exp) > 12 or abs(base) > 10**6:
                    raise UnsafeExpression("exponent too large")
                return base ** int(exp)
            op = _BIN.get(type(node.op))
            if op is None:
                raise UnsafeExpression("operator not allowed")
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise UnsafeExpression("division by zero")
            result = op(left, right)
            if abs(result.numerator).bit_length() > 4000:
                raise UnsafeExpression("number too large")
            return result
        raise UnsafeExpression("expression not allowed")

    return ev(tree)


def fmt(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"


_MIXED = re.compile(r"(?<![\d/.])(-?)(\d+)\s+(\d+)\s*/\s*(\d+)")
_NUMBER = re.compile(r"(?<![\d/.])-?\d+\s+\d+\s*/\s*\d+|-?\d+(?:\.\d+)?(?:\s*/\s*-?\d+)?")


def parse_number(text: str) -> Optional[Fraction]:
    """Parse '5/12', '0.5', '-3', '1 1/2', 'x = 4' ... into a Fraction (first number found)."""
    m = _NUMBER.search((text or "").replace(",", ""))
    if not m:
        return None
    token = m.group(0).strip()
    mixed = _MIXED.fullmatch(token)
    if mixed:   # "1 1/2" is one and a half, not 1
        sign, whole, num, den = mixed.groups()
        if int(den) == 0:
            return None
        value = int(whole) + Fraction(int(num), int(den))
        return -value if sign else value
    token = token.replace(" ", "")
    try:
        if "/" in token:
            n, d = token.split("/")
            return Fraction(int(float(n)), int(float(d))) if float(d) != 0 else None
        return Fraction(token)
    except (ValueError, ZeroDivisionError):
        return None


def numbers_in(text: str) -> List[Fraction]:
    out = []
    for m in _NUMBER.finditer((text or "").replace(",", "")):
        n = parse_number(m.group(0))
        if n is not None:
            out.append(n)
    return out


# ------------------------------------------------------------------------- code running

def run_code(code: str) -> Optional[Dict[str, Any]]:
    """Execute code in the app's process-isolated sandbox. ``None`` if no sandbox is available."""
    try:
        from backend.sandbox import run_student_code
    except Exception:  # noqa: BLE001
        return None
    try:
        result = run_student_code(code)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error_type": type(exc).__name__, "error_message": str(exc), "line": 1, "stdout": ""}
    return {k: v for k, v in result.items() if k != "globals"}


def looks_like_python(text: str) -> bool:
    if "```" in text:
        return True
    code_like = re.compile(
        r"^\s*(def |class |import |from \S+ import |for .+ in .+:|while .+:|if .+:|elif .+:|else:|try:|except|return |print\(|\w+\s*=\s*\S)"
    )
    return sum(1 for line in text.splitlines() if code_like.match(line)) >= 2 or bool(
        re.search(r"\b(def |import |print\()", text)
    )


def extract_python(text: str) -> Optional[str]:
    from .parsing import first_python_block

    block = first_python_block(text)
    if block:
        return block
    if not looks_like_python(text):
        return None
    try:
        from backend.python_debugger import python_debugger

        code, _, _ = python_debugger.split_input(text)
        return code or None
    except Exception:  # noqa: BLE001
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return "\n".join(lines) or None

# ------------------------------------------------------------------------- algebra (SymPy)
# Exact algebra checks: polynomial equations, factor / expand / simplify, derivatives. SymPy's parser evaluates
# Python, so only a strict whitelist of characters (digits, x/y/z, + - * / ^ ( ) and spaces) is ever parsed, and
# huge powers are refused so one message cannot make the server compute for minutes.

_ALG_SAFE = re.compile(r"^[0-9xyz+\-*/^().\s]+$")
_ALG_CHARS = r"[0-9xyzXYZ+\-*/^().\s×−²³]"


def _sympy() -> Any:
    try:
        import sympy  # type: ignore

        return sympy
    except Exception:  # noqa: BLE001 - optional: without it these checks are skipped
        return None


def parse_algebra(text: str) -> Any:
    """A SymPy expression for a short algebra string ('2x^2 + 3x', '(x+2)(x+3)'), or None if unsafe/unparseable."""
    sp = _sympy()
    if sp is None:
        return None
    t = (text or "").strip().strip(".,;:!?").lower()
    t = t.replace("×", "*").replace("−", "-").replace("²", "^2").replace("³", "^3")
    if not t or len(t) > 80 or not _ALG_SAFE.match(t) or not re.search(r"[xyz\d]", t):
        return None
    if re.search(r"(\^|\*\*)\s*\(?\s*-?\d{3,}", t) or re.search(r"\d{13,}", t) or "**" in t.replace("^", ""):
        return None
    from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application,  # type: ignore
                                            parse_expr, standard_transformations)

    try:
        expr = parse_expr(t, local_dict={n: sp.Symbol(n) for n in "xyz"},
                          transformations=standard_transformations + (implicit_multiplication_application, convert_xor))
    except Exception:  # noqa: BLE001 - SyntaxError, TokenError, SympifyError, TypeError...
        return None
    return expr if isinstance(expr, sp.Basic) else None


def sym_str(expr: Any) -> str:
    """'x**2 + 5*x + 6' -> 'x^2 + 5x + 6' (how learners write it)."""
    text = str(expr).replace("**", "^")
    return re.sub(r"(\d)\*([a-z(])", r"\1\2", text).replace(")*(", ")(")


def _equivalent(a: Any, b: Any) -> bool:
    sp = _sympy()
    try:
        return bool(sp.simplify(a - b) == 0)
    except Exception:  # noqa: BLE001
        return False


def _roots_in(text: str) -> Optional[List[Any]]:
    """'x = 2 and x = 3', 'x=2, 3', 'x = -1 or 4' -> [2, 3] as SymPy numbers."""
    m = re.search(r"\bx\s*=\s*(.+)", text or "", re.IGNORECASE)
    if not m:
        return None
    tail = re.split(r"[.?!](?:\s|$)|\n", m.group(1))[0]
    parts = [q for q in re.split(r",|;|\band\b|\bor\b|\bx\s*=", tail, flags=re.IGNORECASE) if q.strip()]
    values = [parse_algebra(q) for q in parts]
    if not values or any(v is None or v.free_symbols for v in values):
        return None
    return values


def _same_roots(a: List[Any], b: List[Any]) -> bool:
    left = list(b)
    for r in a:
        hit = next((i for i, v in enumerate(left) if _equivalent(r, v)), None)
        if hit is None:
            return False
        left.pop(hit)
    return not left


def same_answer(expected: str, got: str, kind: str = "") -> Optional[bool]:
    """Exact comparison of two answers: numbers, root lists ('x = 2 or x = 3') or algebra. None = cannot tell."""
    if kind == "algebra" or (kind == "equation" and " or " in (expected or "")):
        if kind == "equation":
            want, have = _roots_in(expected), _roots_in(got) or _roots_in("x = " + (got or ""))
            return None if want is None or have is None else _same_roots(want, have)
        a, b = parse_algebra(expected), parse_algebra(got)
        return None if a is None or b is None else _equivalent(a, b)
    e, g = parse_number(expected or ""), parse_number(got or "")
    return None if e is None or g is None else e == g


def _compact(text: str) -> str:
    return re.sub(r"[\s*]", "", (text or "").lower()).replace("**", "^")


def reveals_answer(text: str, g: "Grounding") -> bool:
    """Does ``text`` state the verified answer? Numbers are compared exactly; algebra answers by their written form
    (any order of the factors)."""
    if not g.verified_answer:
        return False
    if g.kind == "algebra":
        body = _compact(text)
        forms = {_compact(g.verified_answer)}
        factors = re.findall(r"\([^()]+\)(?:\^\d+)?", g.verified_answer.replace(" ", ""))
        if len(factors) >= 2:
            forms.add("".join(reversed(factors)))
        return any(f and f in body for f in forms)
    if g.kind == "equation" and " or " in g.verified_answer:
        roots = _roots_in(g.verified_answer) or []
        nums = numbers_in(text)
        return bool(roots) and all(any(_equivalent(r, n) for n in nums) for r in roots)
    target = parse_number(g.verified_answer)
    return target is not None and any(n == target for n in numbers_in(text))


_ALG_TASK = re.compile(
    r"\b(?P<task>factori[sz]e|factor|expand|simplify|differentiate|derivative of|d/dx(?: of)?)\s*:?\s*"
    r"(?P<expr>" + _ALG_CHARS + r"+?)\s*(?=,|;|\?|\bi got\b|\bmy answer\b|\bis it\b|\bi think\b|\banswer\b|\bis\b|=|$)",
    re.IGNORECASE,
)
_ALG_CLAIM = re.compile(
    r"(?:\bi got\b|\bmy answer is\b|\bis it\b|\bi think it'?s\b|\banswer\s*(?:is)?\s*:?|=|\bis\b)\s*"
    r"(?P<ans>" + _ALG_CHARS + r"+)", re.IGNORECASE)


# The learner's own prediction of what their code prints: "I think it prints 10", "my guess is [1, 2]".
# "It should print X" is left out on purpose: that is what they WANT, not what they predict it does.
_PREDICTION = re.compile(
    r"(?:\bi (?:think|guess|bet|predict|expect)(?: that)?|\bmy (?:guess|prediction|answer) is|\bpredicted)\s*"
    r"(?:it(?:'ll| will)?|the (?:code|program|output)(?: will)?|this(?: will)?)?\s*"
    r"(?:prints?|outputs?|displays?|shows?|returns?|gives?|is|be)?\s*:?\s*"
    r"(?P<p>`[^`\n]+`|'[^'\n]+'|\"[^\"\n]+\"|[^\n.?!]+)",
    re.IGNORECASE,
)


def _norm_output(text: str) -> str:
    return " ".join((text or "").strip().strip("`'\"").split())


def code_prediction(message: str, code: str) -> Optional[str]:
    """The output the learner predicts, from the prose around their code (never from inside the code)."""
    prose = (message or "").replace(code or "", " ")
    prose = re.sub(r"```.*?```", " ", prose, flags=re.DOTALL)
    m = _PREDICTION.search(prose)
    if not m:
        return None
    guess = _norm_output(m.group("p"))
    return guess or None


def _ground_algebra(question: str, g: "Grounding") -> bool:
    """Polynomial equations of degree 2-4 and factor/expand/simplify/derivative tasks. True if it grounded."""
    sp = _sympy()
    if sp is None:
        return False
    x = sp.Symbol("x")
    # --- polynomial equation in x (linear ones are handled exactly without SymPy above)
    for em in _EQUATION.finditer(question):
        lhs, rhs = parse_algebra(em.group("lhs")), parse_algebra(em.group("rhs"))
        if lhs is None or rhs is None or (lhs - rhs).free_symbols != {x}:
            continue
        try:
            degree = sp.Poly(lhs - rhs, x).degree()
        except Exception:  # noqa: BLE001 - not a polynomial
            continue
        if not 2 <= degree <= 4:
            continue
        roots = [r for r in sp.solve(sp.Eq(lhs, rhs), x) if r.is_real]
        g.kind = "equation"
        g.expression = f"{' '.join(em.group('lhs').split())} = {' '.join(em.group('rhs').split())}"
        g.verified_answer = " or ".join(f"x = {sym_str(r)}" for r in sorted(roots, key=float)) or "no real solution"
        g.facts.append(f"Exact real solutions of {g.expression}: {g.verified_answer}.")
        claimed = _roots_in(question.replace(em.group(0), " "))
        if claimed is not None and roots:
            g.student_answer = " or ".join(f"x = {sym_str(v)}" for v in claimed)
            g.student_correct = _same_roots(roots, claimed)
            g.facts.append(f"The learner's answer {g.student_answer} is {'correct' if g.student_correct else 'NOT correct'}"
                           + ("" if g.student_correct or len(claimed) >= len(roots) else " (some solutions are missing)") + ".")
        return True
    # --- factor / expand / simplify / differentiate
    m = _ALG_TASK.search(question)
    if not m:
        return False
    expr = parse_algebra(m.group("expr"))
    if expr is None or not expr.free_symbols:
        return False
    task = m.group("task").lower()
    if task.startswith("factor"):
        answer, label = sp.factor(expr), "factorised"
    elif task == "expand":
        answer, label = sp.expand(expr), "expanded"
    elif task == "simplify":
        answer, label = sp.simplify(expr), "simplified"
    else:
        answer, label = sp.diff(expr, x), "derivative (d/dx)"
    g.kind = "algebra"
    g.expression = f"{task} {' '.join(m.group('expr').split())}"
    g.verified_answer = sym_str(answer)
    g.facts.append(f"Exact {label} form of {' '.join(m.group('expr').split())}: {g.verified_answer}.")
    cm = _ALG_CLAIM.search(question[m.end():])
    claimed = parse_algebra(cm.group("ans")) if cm else None
    if claimed is not None:
        right = _equivalent(claimed, answer)
        if right and task.startswith("factor"):
            right = isinstance(claimed, (sp.Mul, sp.Pow))          # equal, but must actually be factorised
        elif right and task == "expand":
            right = sp.expand(claimed) == claimed                    # equal, but must actually be expanded
        g.student_answer = sym_str(claimed)
        g.student_correct = bool(right)
        g.facts.append(f"The learner's answer {g.student_answer} is {'correct' if right else 'NOT correct'}"
                       + ("" if right or not _equivalent(claimed, answer) else f" (it is equal, but not {label})") + ".")
    return True


# -------------------------------------------------------------------------- grounding

@dataclass
class Grounding:
    kind: str = "general"  # fraction | arithmetic | equation | python | general
    expression: Optional[str] = None
    verified_answer: Optional[str] = None
    student_answer: Optional[str] = None
    student_correct: Optional[bool] = None
    misconception_id: Optional[str] = None
    candidates: List[str] = field(default_factory=list)   # every buggy rule that fits the answer
    replay: Optional[str] = None
    code: Optional[str] = None
    code_run: Optional[Dict[str, Any]] = None
    facts: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def is_code(self) -> bool:
        return self.kind == "python"

    def facts_block(self) -> str:
        if not self.facts:
            return ""
        return "Verified facts (computed exactly by tools - trust these over your own mental arithmetic):\n" + "\n".join(
            f"- {f}" for f in self.facts
        )


_FRACTION_OP = re.compile(r"(-?\d+)\s*/\s*(\d+)\s*([+\-*×x÷/])\s*(-?\d+)\s*/\s*(\d+)")
_AFTER_EQ = re.compile(
    r"(?:=|\bgot\b|\bget\b|\banswer(?:\s+is)?\b|\bresult(?:\s+is)?\b|\bgives?\b|\bwrote\b|\bsay\b|\bsaid\b)\s*:?\s*(-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?)",
    re.IGNORECASE,
)
_ARITH_CLAIM = re.compile(
    r"(?P<expr>(?:\(?\s*-?\d[\d.,]*\s*\)?\s*[+\-*/×÷^x]\s*)+\(?\s*-?\d[\d.,]*\s*\)?(?:\s*[+\-*/×÷^x]\s*\(?\s*-?\d[\d.,]*\s*\)?)*)\s*=\s*(?P<ans>-?\d[\d.,]*(?:\s*/\s*\d+)?)"
)
_ARITH_ASK = re.compile(
    r"(?:what\s+is|calculate|compute|evaluate|simplify|find|solve|work\s+out)\s+(?P<expr>[\d\s.,+\-*/×÷^()xX]*\d[\d\s.,+\-*/×÷^()xX]*)\??",
    re.IGNORECASE,
)
_EQUATION = re.compile(r"(?P<lhs>[\dx\s.+\-*/()^]*x[\dx\s.+\-*/()^]*|[\d\s.+\-*/()^]+)\s*=\s*(?P<rhs>[\dx\s.+\-*/()^]+)", re.IGNORECASE)


def _solve_linear(lhs: str, rhs: str) -> Optional[Fraction]:
    try:
        lhs_e = normalize_expression(lhs.lower(), "x")
        r = normalize_expression(rhs.lower(), "x")
        f = lambda x: evaluate(lhs_e, {"x": x}) - evaluate(r, {"x": x})  # noqa: E731
        f0, f1, f2 = f(Fraction(0)), f(Fraction(1)), f(Fraction(2))
    except (UnsafeExpression, ZeroDivisionError):
        return None
    slope = f1 - f0
    if slope == 0 or (f2 - f1) != slope:  # constant or not linear
        return None
    return -f0 / slope


def ground(question: str, subject: str = "") -> Grounding:
    """Compute exact facts about the learner's question. Never raises."""
    try:
        return _ground(question, subject)
    except Exception:  # noqa: BLE001 - grounding must never break the pipeline
        return Grounding()


_NUM_TOKEN = r"-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?"
_WORD_OPS = [   # "and", "less" and "over" are left out on purpose: "3 over 4" is a fraction, "3 less than 5" is 5 - 3
    (_NUM_TOKEN, r"plus|added\s+to", "+"),
    (_NUM_TOKEN, r"minus|take\s+away", "-"),
    (_NUM_TOKEN, r"times|multiplied\s+by", "×"),
    (r"-?\d+\s*/\s*\d+", r"of", "×"),   # only "1/2 of 3/4" or "1/2 of 8": "2 of 5 students" is not a product
    (_NUM_TOKEN, r"divided\s+by", "÷"),
]


def _mixed_to_improper(match: "re.Match") -> str:
    sign, whole, num, den = match.groups()
    return f"{sign}{int(whole) * int(den) + int(num)}/{den}" if int(den) else match.group(0)


def words_to_symbols(text: str) -> str:
    """'3/5 plus 1/10' -> '3/5 + 1/10', '1/2 of 3/4' -> '1/2 × 3/4', '1 1/2' -> '3/2', so the exact checks see the
    real operation. Only words standing between two numbers are replaced ('half of the class' is left alone)."""
    out = _MIXED.sub(_mixed_to_improper, text or "")
    for left, words, sym in _WORD_OPS:
        out = re.sub(rf"(?<![\d/.])({left})\s+(?:{words})\s+(?=-?\d)", rf"\1 {sym} ", out, flags=re.IGNORECASE)
    return out


def _ground(question: str, subject: str) -> Grounding:
    g = Grounding()
    is_python_subject = subject.strip().lower() in PYTHON_SUBJECTS
    if not (is_python_subject or looks_like_python(question)):
        question = words_to_symbols(question)

    # --- fractions (+ buggy-rule detection using the repo's Brown & Burton rules)
    m = _FRACTION_OP.search(question)
    if m and not (is_python_subject and "```" in question):
        a, b, c, d = int(m.group(1)), int(m.group(2)), int(m.group(4)), int(m.group(5))
        op = m.group(3)
        if b != 0 and d != 0:
            fa, fb = Fraction(a, b), Fraction(c, d)
            sym = {"+": "+", "-": "-", "*": "×", "×": "×", "x": "×", "÷": "÷", "/": "÷"}[op]
            try:
                exact = {"+": fa + fb, "-": fa - fb, "×": fa * fb, "÷": fa / fb}[sym]
            except ZeroDivisionError:
                exact = None
            if exact is not None:
                g.kind = "fraction"
                g.expression = f"{a}/{b} {sym} {c}/{d}"
                g.verified_answer = fmt(exact)
                g.facts.append(f"Exact value: {g.expression} = {g.verified_answer}.")
                student = None
                after = question[m.end():]
                sm = _AFTER_EQ.search(after)
                if not sm:   # "I got 5/6 for 1/2 + 1/3": the answer can come before the problem too
                    before = list(_AFTER_EQ.finditer(question[:m.start()]))
                    sm = before[-1] if before else None
                if sm:
                    student = parse_number(sm.group(1))
                if student is not None:
                    g.student_answer = fmt(student)
                    g.student_correct = student == exact
                    g.facts.append(
                        f"The learner's answer {g.student_answer} is {'correct' if g.student_correct else 'NOT correct'}."
                    )
                    if not g.student_correct and sym in {"+", "÷"}:
                        _match_buggy_rule(g, sym, a, b, c, d, student)
                return g

    # --- python code
    if is_python_subject or looks_like_python(question):
        code = extract_python(question)
        if code and (is_python_subject or looks_like_python(code)):
            g.kind = "python"
            g.code = code
            g.code_run = run_code(code)
            run = g.code_run
            if run is None:
                g.facts.append("(The code could not be executed here; reason about it carefully.)")
            elif run.get("success"):
                out = (run.get("stdout") or "").strip()
                g.facts.append(
                    "Running the learner's code succeeded without an exception."
                    + (f" Exact output: {out!r}." if out else " It printed nothing.")
                )
                guess = code_prediction(question, code)
                if guess is not None and out:
                    # Code tracing: compare the learner's prediction with the real output, exactly.
                    g.verified_answer = out
                    g.student_answer = guess
                    g.student_correct = _norm_output(out) == guess
                    g.facts.append(f"The learner predicted the output {guess!r}; the real output is {out!r}, so the "
                                   f"prediction is {'correct' if g.student_correct else 'NOT correct'}.")
            else:
                g.facts.append(
                    f"Running the learner's code raised {run.get('error_type')} at line {run.get('line')}: "
                    f"{run.get('error_message')}. Output before the error: {(run.get('stdout') or '').strip()!r}."
                )
                try:   # name the misconception from the run itself (backend is optional for this package)
                    from backend import python_diagnosis
                    found = python_diagnosis.diagnose(code, run)
                except Exception:  # noqa: BLE001
                    found = None
                if found:
                    g.misconception_id = found["concept"]
                    g.facts.append(f"What the run shows: {found['title']}. {found['evidence']}")
            return g

    # --- arithmetic claim "12 * 7 = 82"
    m = _ARITH_CLAIM.search(question)
    if m:
        try:
            exact = evaluate(normalize_expression(m.group("expr")))
            claimed = parse_number(m.group("ans"))
        except UnsafeExpression:
            exact, claimed = None, None
        if exact is not None:
            g.kind = "arithmetic"
            g.expression = " ".join(m.group("expr").split())
            g.verified_answer = fmt(exact)
            g.facts.append(f"Exact value: {g.expression} = {g.verified_answer}.")
            if claimed is not None:
                g.student_answer = fmt(claimed)
                g.student_correct = claimed == exact
                g.facts.append(
                    f"The learner's answer {g.student_answer} is {'correct' if g.student_correct else 'NOT correct'}."
                )
            return g

    # --- linear equation in x
    for em in _EQUATION.finditer(question):
        lhs, rhs = em.group("lhs").strip(" ."), em.group("rhs").strip(" .")
        if "x" not in (lhs + rhs).lower():
            continue
        if re.fullmatch(r"\s*x\s*", lhs, re.IGNORECASE) and re.fullmatch(r"\s*-?[\d./]+\s*", rhs):
            continue  # that is an answer ("x = 4"), not the equation
        root = _solve_linear(lhs, rhs)
        if root is None:
            continue
        g.kind = "equation"
        g.expression = f"{' '.join(lhs.split())} = {' '.join(rhs.split())}"
        g.verified_answer = f"x = {fmt(root)}"
        g.facts.append(f"Exact solution of {g.expression}: {g.verified_answer}.")
        rest = question.replace(em.group(0), " ")
        am = re.search(r"\bx\s*=\s*(-?\d+(?:\.\d+)?(?:\s*/\s*\d+)?)", rest, re.IGNORECASE)
        if am:
            claimed = parse_number(am.group(1))
            if claimed is not None:
                g.student_answer = f"x = {fmt(claimed)}"
                g.student_correct = claimed == root
                g.facts.append(
                    f"The learner's answer {g.student_answer} is {'correct' if g.student_correct else 'NOT correct'}."
                )
        return g

    # --- polynomial equations, factor/expand/simplify, derivatives (exact, with SymPy)
    if _ground_algebra(question, g):
        return g

    # --- plain "what is 12*7+3?"
    m = _ARITH_ASK.search(question)
    if m:
        expr = m.group("expr").strip(" ?.")
        rest = question[m.end():]
        # A bare fraction ("what is 1/2 ...") is a number, not a sum; and if words we could not read join it to
        # another number ("what is 1/2 squared ... 3/4"), we do not know the question, so we claim nothing.
        bare_fraction = re.fullmatch(r"\(?\s*-?\d+\s*/\s*\d+\s*\)?", expr) is not None
        unread_operand = re.match(r"\s*[a-zA-Z][a-zA-Z\s]{0,20}?\s-?\d", rest) is not None
        if bare_fraction or unread_operand:
            return g
        if re.search(r"\d\s*[+\-*/×÷^xX]\s*\(?\d", expr):
            try:
                exact = evaluate(normalize_expression(expr))
            except UnsafeExpression:
                exact = None
            if exact is not None:
                g.kind = "arithmetic"
                g.expression = " ".join(expr.split())
                g.verified_answer = fmt(exact)
                g.facts.append(f"Exact value: {g.expression} = {g.verified_answer}.")
                return g
    return g


def _match_buggy_rule(g: Grounding, sym: str, a: int, b: int, c: int, d: int, student: Fraction) -> None:
    try:
        from backend import backend_code
    except Exception:  # noqa: BLE001
        return
    operation = "fraction_add" if sym == "+" else "fraction_div"
    try:
        hits = backend_code.match_bugs(operation, a, b, c, d, student)
    except Exception:  # noqa: BLE001
        return
    g.candidates = list(hits)
    if len(hits) > 1:
        names = [getattr(backend_code, "EXPLANATIONS", {}).get(h, {}).get("title", h) for h in hits]
        g.facts.append("The learner's answer fits more than one buggy rule equally well (" + "; ".join(
            f"'{n}' ({h})" for n, h in zip(names, hits)) + "). Do not claim one for certain: name both and ask one "
            "question that tells them apart.")
    if not hits:
        return
    bug_id = hits[0]
    g.misconception_id = bug_id
    try:
        g.replay = backend_code.generate_replay(bug_id, a, b, c, d)
    except Exception:  # noqa: BLE001 - a malformed rule must not break grounding
        g.replay = None
    title = getattr(backend_code, "EXPLANATIONS", {}).get(bug_id, {}).get("title", bug_id)
    if len(hits) > 1:
        g.facts.append(f"For example, the rule '{title}' ({bug_id}) gives it" + (f": {g.replay}" if g.replay else "."))
    else:
        g.facts.append(f"The learner's wrong answer is exactly what the buggy rule '{title}' ({bug_id}) produces"
                       + (f": {g.replay}" if g.replay else "."))
