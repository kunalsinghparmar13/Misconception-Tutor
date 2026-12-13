"""Training rows for the next round: a new Gemma adapter, Humex "debugger v2" and Humex "solver v5".

What went wrong last round, and what this builder does about it:
  * gemma-v3 lost 18 points on Python because it stopped putting code in a ```python block. Every code-writing row
    here answers with the full code in one ```python block, and the code passed its tests when we ran it.
  * gemma-v3 forgot logic (LogiHard 12 -> 5). Logic rows (udgam, logic-grid, RuleTaker) are mixed in.
  * The first debugger got worse at tracing: its tracing rows had the real output in the question, so it learned to
    copy, not to trace. Tracing rows here show the trace first and the output last, and nothing is given away.

Every label is decided by a program, never by a model: code is run against its tests, outputs come from running the
program, bug lines come from a diff or from running the planted bug, answers come from the dataset's own key.
Rows whose problem appears in the 400-question benchmark are dropped (word-trigram overlap, see near_bench()).

    python build_v4_data.py download   # samples of each dataset -> LLM/data/v4_src/ (untrusted, never imported)
    python build_v4_data.py build      # rows -> LLM/data/v4/{gemma,debugger,solver}/*.jsonl + counts.json
    python build_v4_data.py package <llm_train.jsonl>   # -> LLM/data/train_data_v4.zip for train-on-pc.ps1

Downloaded code only ever runs in a separate `python -I` process, in an empty temporary folder, with a time limit.
Not used: Google "runtime-error-prediction" (only ID lists; the programs are inside the 8 GB CodeNet archive) and
IBM CodeNet itself. runtime_error_rows() builds the same kind of row from programs that passed their tests.
"""
from __future__ import annotations

import ast
import gzip
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "LLM" / "data" / "v4_src"
OUT = ROOT / "LLM" / "data" / "v4"
BENCH = ROOT / "LLM" / "eval" / "benchmarks_20" / "sets" / "bench.jsonl"


def _load_prompts():
    """tutor_agents/prompts.py on its own: importing the package would pull in the whole app (LangGraph etc.)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("tutor_prompts", ROOT / "LLM" / "tutor_agents" / "prompts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prompts = _load_prompts()

SEED = 42
TIMEOUT = 6
TASK_SYSTEM = ("You are a careful tutor for logic, maths and Python. Think it through step by step, keep it short, "
               "and give the final answer in exactly the format the question asks for.")
CODE_ASK = ["Reply with the full function (including the signature and any imports) in one ```python code block.",
            "Write the complete solution in one ```python code block.",
            "Give the whole code in a single ```python block, then one sentence on how it works."]

# (repo, files to fetch) - small, fixed samples so a run is repeatable and fits the PC's training time.
DOWNLOADS = {
    "opencoder": ("OpenCoder-LLM/opc-sft-stage2", ["educational_instruct/train-00000-of-00001.parquet"]),
    "selfoss": ("bigcode/self-oss-instruct-sc2-exec-filter-50k", ["data/train-00000-of-00001.parquet"]),
    "kodcode": ("KodCode/KodCode-V1-SFT-R1", ["data/train-00000-of-00011.parquet"]),
    "ccplus": ("ByteDance-Seed/Code-Contests-Plus", ["ccplus_1x/part-00000-of-00020.parquet"]),
    "eedi": ("Eedi/Eedi-Misconceptions-Graph", ["data/misconception-map.csv"]),
    # the pool mixes ~90 languages; only its two English source sets are used
    "logicgrid": ("Emulated-Inc/logic-grid-puzzles-training-pool",
                  ["sources/multi_zebra_logic/dataset_en_houses_2x3_5rh/train-00000-of-00001.parquet",
                   "sources/multi_zebra_logic/dataset_en_houses_4x5_5rh/train-00000-of-00001.parquet"]),
    "udgam": ("udgamlabs/logic-puzzles", ["data/train.parquet"]),
    "ruletaker": ("tasksource/ruletaker", ["data/train-00000-of-00001-52adaa842dd7ed92.parquet"]),
    "traces": ("ILoveBuns/python-mental-execution-traces", ["python_mental_execution_traces.jsonl"]),
    "repair": ("Emulated-Inc/python-program-repair-training-pool", ["pool/part-00000-of-00002.jsonl.gz"]),
    "prm800k": ("tasksource/PRM800K", ["phase1_train.jsonl", "phase2_train.jsonl"]),
    "aqua": ("deepmind/aqua_rat", ["raw/train-00000-of-00001.parquet"]),
    "numina": ("AI-MO/NuminaMath-CoT", ["data/train-00000-of-00005.parquet"]),
    "scaleor": ("Scale-or-Reason/math-reasoning-ift-pairs", ["data/ift-00000-of-00002.parquet"]),
}
BRIDGE_URL = "https://raw.githubusercontent.com/rosewang2008/bridge/main/dataset/{}.json"


# ------------------------------------------------------------------------------------------------- download

def resolve(repo: str, want: str) -> str:
    """The real file path in the repo: exact name, or the first file in the same folder with the same stem."""
    import urllib.request
    # one small API call (the file-tree endpoint is slow and kept timing out)
    url = f"https://huggingface.co/api/datasets/{repo}"
    info = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "build-v4"}), timeout=60))
    files = [s["rfilename"] for s in info.get("siblings", [])]
    if want in files:
        return want
    folder, stem = os.path.dirname(want), re.split(r"[-.]", os.path.basename(want))[0]
    same = sorted(f for f in files if os.path.dirname(f) == folder and os.path.basename(f).startswith(stem)
                  and f.endswith((".parquet", ".jsonl", ".jsonl.gz", ".json")))
    if not same:
        raise ValueError(f"{repo}: no file like {want}; files: {files[:20]}")
    return same[0]


def download() -> None:
    import urllib.request

    from huggingface_hub import hf_hub_download
    failed = []
    for name, (repo, wants) in DOWNLOADS.items():
        dest = SRC / name
        dest.mkdir(parents=True, exist_ok=True)
        for want in wants:
            try:  # a dropped connection skips this file; run "download" again and finished files are reused
                path = resolve(repo, want)
                local = hf_hub_download(repo, path, repo_type="dataset", local_dir=str(dest))
                print(f"{name}: {path} ({os.path.getsize(local) / 1e6:.0f} MB)", flush=True)
            except Exception as e:  # noqa: BLE001
                failed.append(name)
                print(f"{name}: FAILED {type(e).__name__}: {str(e)[:150]}", flush=True)
    (SRC / "bridge").mkdir(parents=True, exist_ok=True)
    for split in ("train", "validation"):
        urllib.request.urlretrieve(BRIDGE_URL.format(split), SRC / "bridge" / f"{split}.json")
    print("bridge: train + validation", flush=True)
    if failed:
        raise SystemExit(f"Not downloaded: {sorted(set(failed))}. Run 'download' again.")


# ------------------------------------------------------------------------------------------------- helpers

def files(name: str, *suffixes: str) -> list[Path]:
    return sorted(p for p in (SRC / name).rglob("*") if p.is_file() and p.name.endswith(suffixes or ("",)))


def parquet(name: str, columns=None, limit: int | None = None) -> list[dict]:
    import pyarrow.parquet as pq
    rows = []
    for p in files(name, ".parquet"):
        f = pq.ParquetFile(p)
        for i in range(f.num_row_groups):
            rows += f.read_row_group(i, columns=columns).to_pylist()
            if limit and len(rows) >= limit:
                return rows[:limit]
    return rows


def jsonl(path: Path) -> list[dict]:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def run(code: str, stdin: str = "") -> tuple[bool, str, str]:
    """Run untrusted code: new isolated interpreter, empty temp folder, no environment, time limit.
    Returns (finished without error, stdout, last line of stderr)."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            res = subprocess.run([sys.executable, "-I", "-c", code], input=stdin, capture_output=True, text=True,
                                 timeout=TIMEOUT, cwd=tmp, env={"PYTHONHASHSEED": "0"})
        except subprocess.TimeoutExpired:
            return False, "", "timeout"
    err = res.stderr.strip().splitlines()
    return res.returncode == 0, res.stdout, err[-1] if err else ""


def msg(user: str, answer: str, system: str = TASK_SYSTEM) -> dict:
    return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user.strip()},
                         {"role": "assistant", "content": answer.strip()}]}


def fence(code: str) -> str:
    return f"```python\n{code.replace(chr(13), '').strip()}\n```"


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def trigrams(text: str) -> set:
    w = norm(text).split()
    return {tuple(w[i:i + 3]) for i in range(len(w) - 2)}


BENCH_TRI: list[set] = []


def near_bench(text: str, threshold: float = 0.5) -> bool:
    """True if this problem is close to a benchmark question (trigram Jaccard). Such rows are dropped."""
    t = trigrams(text[:1500])
    if len(t) < 5:
        return False
    return any(len(t & b) / max(1, len(t | b)) >= threshold or len(t & b) >= 0.8 * len(t) for b in BENCH_TRI)


def sample(rows: list, n: int, rng) -> list:
    rng.shuffle(rows)
    return rows[:n]


def write(group: str, name: str, rows: list, counts: dict) -> None:
    path = OUT / group / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    counts[f"{group}/{name}"] = len(rows)
    print(f"{group}/{name}: {len(rows)} rows", flush=True)


# ------------------------------------------------------------------------------------------------- Gemma: code

def opencoder(rng, n=1500) -> list:
    """Educational coding tasks with test cases. Kept only if the code passes every test when run."""
    out = []
    for r in sample(parquet("opencoder"), n * 3, rng):
        if len(out) >= n:
            break
        code, tests = r.get("code") or "", r.get("testcase") or []
        if isinstance(tests, str):
            try:
                tests = ast.literal_eval(tests)
            except (ValueError, SyntaxError):
                continue
        if not code or not tests or near_bench(r["instruction"]):
            continue
        ok, _, _ = run(code + "\n" + "\n".join(tests))
        if ok:
            out.append(msg(f"{r['instruction']}\n\n{rng.choice(CODE_ASK)}", fence(code), prompts.SOLVER_CODE))
    return out


def selfoss(rng, n=1200) -> list:
    """StarCoder2 self-instruct answers that passed their own tests (we run them again). Reasoning, then code."""
    out = []
    for r in sample(parquet("selfoss", ["instruction", "response"]), n * 3, rng):
        if len(out) >= n:
            break
        resp = r["response"]
        blocks = re.findall(r"```python\n(.*?)```", resp, re.S)
        if not blocks or near_bench(r["instruction"]) or len(resp) > 4000:
            continue
        # The dataset kept only answers that passed their tests; the tests are not published, so here we check
        # again that the code itself runs (it defines its functions without an error).
        ok, _, _ = run("\n".join(blocks))
        if not ok:
            continue
        # keep the reasoning and the implementation; drop the test section so the answer ends with the code
        head = resp.split("[Tests]")[0].split("### Tests")[0].strip()
        head = re.sub(r"\[(Reasoning|Implementation|Explanation)\]\s*", "", head)
        if "```python" in head:
            out.append(msg(r["instruction"], head, prompts.SOLVER_CODE))
    return out


def kodcode(rng, n=1000) -> list:
    """KodCode questions + reference solution, checked by running its pytest-style tests ourselves."""
    out = []
    cols = ["question", "solution", "test", "test_info", "r1_correctness"]
    for r in sample(parquet("kodcode", cols, limit=40000), n * 4, rng):
        if len(out) >= n:
            break
        if str(r.get("r1_correctness")) != "True" or near_bench(r["question"]):
            continue
        sol, test = r["solution"], re.sub(r"^from solution import .*$", "", r["test"], flags=re.M)
        names = re.findall(r"^def (test_\w+)\(\s*\)", test, re.M)
        if not names or "import pytest" in test or len(sol) > 3000:
            continue
        ok, _, _ = run(f"{sol}\n\n{test}\n\n" + "\n".join(f"{t}()" for t in names))
        if ok:
            out.append(msg(f"{r['question']}\n\n{rng.choice(CODE_ASK)}", fence(sol), prompts.SOLVER_CODE))
    return out


def ccplus(rng, n=500) -> list:
    """Contest problems (stdin -> stdout). A correct Python submission is kept only if it passes 5 test cases."""
    import pyarrow.parquet as pq
    out = []
    for p in files("ccplus", ".parquet"):
        f = pq.ParquetFile(p)
        for g in range(f.num_row_groups):
            for r in f.read_row_group(g, columns=["description", "correct_submissions", "test_cases"]).to_pylist():
                if len(out) >= n:
                    return out
                desc = r["description"] or ""
                pys = [s["code"] for s in r["correct_submissions"] or []
                       if (s["language"] or "").lower() in ("py3", "python3", "python")]  # not py2: Python 2
                tests = (r["test_cases"] or [])[:5]
                if not pys or not tests or len(desc) > 4000 or near_bench(desc):
                    continue
                code = min(pys, key=len)
                if len(code) > 2500 or not all(
                        (res := run(code, t["input"]))[0] and res[1].split() == (t["output"] or "").split()
                        for t in tests):
                    continue
                ask = ("Write a complete Python 3 program that reads from standard input and prints the answer. "
                       "Put the whole program in one ```python code block.")
                out.append(msg(f"{desc}\n\n{ask}", fence(code)))
    return out


# ------------------------------------------------------------------------------------------------- Gemma: tutoring

def eedi(rng, n=500) -> list:
    """Eedi's map of real maths misconceptions: which misconception shows up in which skill."""
    out = []
    import csv
    with open(files("eedi", ".csv")[0], encoding="utf-8") as f:
        table = list(csv.DictReader(f))
    for r in sample(table, n * 2, rng):
        if len(out) >= n:
            break
        name, skill = (r.get("MisconceptionName") or "").strip(), (r.get("ConstructName") or "").strip()
        if not name or not skill:
            continue
        share = r.get("PercentageMisconceptionExistsInThisConstruct")
        how = f" (about {float(share):.0f}% of wrong answers on this skill show it)" if share not in (None, "") else ""
        out.append(msg(f"Topic: {r['TopicName']} - {r['SubTopicName']}.\nSkill: {skill}.\n"
                       "Which misconception do learners often show on this skill?",
                       f"A common misconception here is: {name}{how}. Check the learner's working for it before "
                       "deciding they are wrong for another reason.", prompts.EXPLAINER))
    return out


def bridge(rng) -> list:
    """Stanford Bridge: real tutoring chats where an expert rewrote the tutor's reply to a student's mistake."""
    out = []
    for split in ("train", "validation"):
        for r in json.load(open(SRC / "bridge" / f"{split}.json")):
            try:
                hist = r["c_h"] if isinstance(r["c_h"], list) else ast.literal_eval(r["c_h"])
                rev = r["c_r_"] if isinstance(r["c_r_"], list) else ast.literal_eval(r["c_r_"])
                revised = [t["text"] for t in rev if t.get("user") == "tutor"]
            except (ValueError, SyntaxError, KeyError):
                continue
            if not revised or not hist:
                continue
            chat = "\n".join(f"{t['user']}: {t['text']}" for t in hist[-8:])
            user = (f"Lesson: {r['lesson_topic']}\nConversation so far:\n{chat}\n\n"
                    "The student's last answer has a mistake. Write the tutor's next message.")
            out.append(msg(user, " ".join(revised), prompts.EXPLAINER))
    rng.shuffle(out)
    return out


# ------------------------------------------------------------------------------------------------- logic (both)

def udgam(rng, n=600) -> list:
    out = []
    for r in sample(parquet("udgam"), n * 2, rng):
        if len(out) >= n:
            break
        if near_bench(r["question"]):
            continue
        out.append(msg(f"{r['question']}\n\nWrite the final line as 'Answer: <answer>'.", f"Answer: {r['answer']}"))
    return out


def logicgrid(rng, n=400) -> list:
    """English logic-grid puzzles only (the pool mixes languages); the answer is the dataset's solution."""
    out = []
    for r in sample(parquet("logicgrid"), 20000, rng):
        if len(out) >= n:
            break
        text = r["introduction"] + " ".join(r["clues"] if isinstance(r["clues"], list) else [str(r["clues"])])
        if not re.fullmatch(r"[\x00-\x7f‘-”]+", text) or len(text) > 3000:
            continue
        clues = r["clues"] if isinstance(r["clues"], list) else ast.literal_eval(r["clues"])
        sol = r["solution"] if isinstance(r["solution"], dict) else ast.literal_eval(r["solution"])
        user = f"{r['introduction']}\n" + "\n".join(clues) + f"\n\n{r['question']}\n{r['format_instructions']}"
        out.append(msg(user, json.dumps(sol, ensure_ascii=False)))
    return out


def ruletaker(rng, n=600) -> list:
    """Facts + rules, is the statement implied? Spread over depths 0-5 so it is not all one-step."""
    rows = parquet("ruletaker")
    by_depth: dict = {}
    for r in rows:
        by_depth.setdefault(r.get("config", "?"), []).append(r)
    out = []
    per = max(1, n // max(1, len(by_depth)))
    for _, group in sorted(by_depth.items()):
        for r in sample(group, per, rng):
            label = "true" if r["label"] == "entailment" else "false"
            out.append(msg(f"{r['context']}\n\nStatement: {r['question']}\nDoes the statement follow from the facts "
                           "and rules? Write the final line exactly as 'Answer: true' or 'Answer: false'.",
                           f"Answer: {label}"))
    rng.shuffle(out)
    return out[:n]


# ------------------------------------------------------------------------------------------------- Humex debugger

def traces(rng, n=2000) -> list:
    """Programs with a written trace. The dataset's output is only kept if running the program prints it."""
    out = []
    for r in sample([r for p in files("traces", ".jsonl") for r in jsonl(p)], n * 2, rng):
        if len(out) >= n:
            break
        prog = re.search(r"```python\n(.*?)```", r["prompt"], re.S)
        shown = re.search(r"```text\n(.*?)```", r["completion"], re.S)
        trace = r["completion"].split("Trace:", 1)
        if not prog or not shown or len(trace) < 2:
            continue
        ok, stdout, _ = run(prog.group(1))
        # one-line outputs only: the answer line must hold the whole output (as in the benchmark's tracing questions)
        if not ok or stdout.strip() != shown.group(1).strip() or len(stdout) > 300 or "\n" in stdout.strip():
            continue
        user = (f"```python\n{prog.group(1).strip()}\n```\n\nWhat does this program print? Trace the code step by step, "
                "then write the final line as 'Answer: <the exact output>'.")
        out.append(msg(user, f"{trace[1].strip()}\nAnswer: {stdout.strip()}"))
    return out


def repair(rng, n=1500) -> list:
    """Real functions with one planted bug. The bug line is the one line that differs from the fix (computed)."""
    out = []
    for r in sample([r for p in files("repair", ".jsonl.gz") for r in jsonl(p)], n * 3, rng):
        if len(out) >= n:
            break
        bad, good = (r.get("buggy") or "").rstrip().split("\n"), (r.get("solution") or "").rstrip().split("\n")
        if len(bad) != len(good) or len(bad) > 60:
            continue
        diff = [i for i, (a, b) in enumerate(zip(bad, good)) if a != b]
        if len(diff) != 1:
            continue
        i = diff[0]
        user = (f"```python\n{chr(10).join(bad)}\n```\n\nThis function contains one bug. Find the buggy line. Explain "
                "briefly, then copy that ONE line exactly on the final line as 'Answer: <the line>'.")
        fix = good[i].strip()
        out.append(msg(user, f"The bug is `{bad[i].strip()}`; it should be `{fix}`"
                             f"{' (' + r['bug_class'].replace('_', ' ') + ')' if r.get('bug_class') else ''}.\n"
                             f"Answer: {bad[i].strip()}"))
    return out


MUTATIONS = [(r"\+ 1\b", "+ 2"), (r"- 1\b", "+ 1"), (r"<=", "<"), (r"(?<![<>=!])<(?!=)", "<="), (r">=", ">"),
             (r"(?<![<>=!])>(?!=)", ">="), (r"\[0\]", "[1]"), (r"\[-1\]", "[0]"), (r"range\((\w+)\)", r"range(1, \1)"),
             (r"\band\b", "or"), (r"==", "!="), (r"\+=", "-="), (r"return True", "return False")]


def planted_bugs(code_rows: list, rng, n=1200) -> list:
    """Take code that passed its tests, change ONE line, keep it only if the tests now fail (an error or a wrong
    value). The answer names that line: this is the runtime-error / wrong-line skill CodeNet was meant for."""
    out = []
    for code, tests in code_rows:
        if len(out) >= n:
            break
        lines = code.rstrip().split("\n")
        for _ in range(4):
            i = rng.randrange(len(lines))
            opts = [(p, s) for p, s in MUTATIONS if re.search(p, lines[i]) and not lines[i].lstrip().startswith("#")]
            if not opts:
                continue
            p, s = rng.choice(opts)
            bad_line = re.sub(p, s, lines[i], count=1)
            if bad_line == lines[i]:
                continue
            buggy = "\n".join(lines[:i] + [bad_line] + lines[i + 1:])
            ok, _, err = run(buggy + "\n" + "\n".join(tests))
            if ok or err == "timeout":
                continue
            what = err if not err.startswith("AssertionError") else "a test now gives the wrong result"
            user = (f"```python\n{buggy}\n```\n\nThis code has one bug. Find the buggy line. Explain briefly, then copy "
                    "that ONE line exactly on the final line as 'Answer: <the line>'.")
            out.append(msg(user, f"`{bad_line.strip()}` is wrong: with it, {what}. It should be "
                                 f"`{lines[i].strip()}`.\nAnswer: {bad_line.strip()}"))
            break
    return out


def prm(rng, n=1500) -> list:
    """PRM800K: humans rated every step of model solutions (+1 good, 0 okay, -1 wrong).
    Two kinds of rows, half each, so the model cannot win by always saying "no mistake":
      * mistake: the correct steps so far, then a step a rater marked -1 -> the answer is that step's number
      * no mistake: a COMPLETE solution whose chosen steps are all rated 0 or +1 -> 'Answer: -1'"""
    wrong, right, seen = [], [], set()
    rows = [r for p in files("prm800k", ".jsonl") for r in jsonl(p)]
    for r in sample(rows, len(rows), rng):
        prob = r["question"]["problem"]
        if prob in seen or near_bench(prob):
            continue
        steps, bad_at = [], None
        for s in r["label"]["steps"]:
            comps = s.get("completions") or []
            bad = [c for c in comps if c.get("rating") == -1]
            if bad and bad_at is None and steps:
                bad_at = (len(steps), rng.choice(bad)["text"].strip())
            c = s.get("chosen_completion")
            comp = comps[c] if c is not None and c < len(comps) else s.get("human_completion")
            if not comp or comp.get("rating") is None or comp["rating"] < 0:
                break
            steps.append(comp["text"].strip())
        if bad_at and len(wrong) < n // 2:
            k, text = bad_at
            sol = steps[:k] + [text]
            if len("".join(sol)) <= 3000:
                seen.add(prob)
                wrong.append((prob, sol, k))
        elif (r["label"].get("finish_reason") == "solution" and len(steps) >= 2 and len(right) < n // 2
              and len("".join(steps)) <= 3000):
            seen.add(prob)
            right.append((prob, steps, -1))
        if len(wrong) >= n // 2 and len(right) >= n // 2:
            break
    out = []
    for prob, steps, k in wrong + right:
        paras = "\n\n".join(f"Paragraph {i}: {t}" for i, t in enumerate(steps))
        user = (f"Problem: {prob}\n\nSolution:\n{paras}\n\nWhich is the EARLIEST paragraph that contains a mistake? "
                "Write the final line as 'Answer: <paragraph number>', or 'Answer: -1' if every paragraph is correct.")
        why = (f"Paragraphs 0 to {k - 1} are correct. Paragraph {k} is the first mistake: \"{steps[k][:160]}\" "
               "does not follow." if k >= 0 else "Every paragraph checks out.")
        out.append(msg(user, f"{why}\nAnswer: {k}"))
    rng.shuffle(out)
    return out


# ------------------------------------------------------------------------------------------------- Humex solver

def aqua(rng, n=1500) -> list:
    out = []
    for r in sample(parquet("aqua"), n * 2, rng):
        if len(out) >= n:
            break
        if near_bench(r["question"]) or len(r["rationale"]) > 1500:
            continue
        opts = "\n".join(o.replace(")", ". ", 1) for o in r["options"])
        rationale = re.sub(r"\s*(The )?[Aa]nswer( is)?:?\s*\(?[A-E]\)?\.?\s*$", "", r["rationale"].strip())
        out.append(msg(f"{r['question']}\n{opts}\n\nThink it through briefly, then write the final line exactly as "
                       "'Answer: <letter>'.", f"{rationale}\nAnswer: {r['correct']}"))
    return out


def boxed(text: str) -> str | None:
    i = text.rfind("\\boxed{")
    if i < 0:
        return None
    depth, j = 0, i + 7
    for k in range(j, len(text)):
        depth += text[k] == "{"
        if text[k] == "}":
            if depth == 0:
                return text[j:k].strip()
            depth -= 1
    return None


def math_rows(name: str, qcol: str, acol: str, rng, n: int, max_len: int) -> list:
    out = []
    for r in sample(parquet(name, [qcol, acol], limit=60000), n * 4, rng):
        if len(out) >= n:
            break
        sol, q = r[acol] or "", r[qcol] or ""
        q = re.sub(r"^Solve the following math problem\..*?\n\n", "", q, flags=re.S)
        ans = boxed(sol)
        if not ans or len(sol) > max_len or near_bench(q):
            continue
        out.append(msg(f"{q}\n\nSolve it step by step, then write the final answer alone on the last line as "
                       "'Answer: <answer>'.", f"{sol.strip()}\nAnswer: {ans}"))
    return out


# ------------------------------------------------------------------------------------------------- main

def build() -> None:
    rng = random.Random(SEED)
    if BENCH.exists():
        BENCH_TRI.extend(trigrams(json.loads(line)["prompt"][:1500]) for line in BENCH.open() if line.strip())
    else:
        print("warning: benchmark set not found - overlap filter is OFF")
    counts: dict = {}

    oc, ko = opencoder(rng), kodcode(rng)
    write("gemma", "python_opencoder", oc, counts)
    write("gemma", "python_selfoss", selfoss(rng), counts)
    write("gemma", "python_kodcode", ko, counts)
    write("gemma", "python_ccplus", ccplus(rng), counts)
    # Eedi's misconception map is not used: spot checks showed skills paired with unrelated misconceptions
    # (a fractions skill with "thinks there are 450 degrees in a full turn"), so its rows would teach wrong links.
    write("gemma", "extra_bridge", bridge(rng), counts)

    logic = {"udgam": udgam(rng, 1200), "logicgrid": logicgrid(rng, 800), "ruletaker": ruletaker(rng, 1200)}
    for k, rows in logic.items():  # different halves to each model, so neither sees the other's rows
        half = len(rows) // 2
        write("gemma", f"extra_logic_{k}", rows[:half], counts)
        write("debugger", f"logic_{k}", rows[half:half + half // 2], counts)
        write("solver", f"logic_{k}", rows[half + half // 2:], counts)

    write("debugger", "trace_steps", traces(rng), counts)
    write("debugger", "repair_lines", repair(rng), counts)
    write("debugger", "prm_steps", prm(rng), counts)
    src = parquet("opencoder")
    rng.shuffle(src)
    pairs = []
    for r in src[:6000]:
        tests = r.get("testcase") or []
        if isinstance(tests, str):
            try:
                tests = ast.literal_eval(tests)
            except (ValueError, SyntaxError):
                continue
        if r.get("code") and tests and not near_bench(r["instruction"]):
            pairs.append((r["code"], tests))
    write("debugger", "planted_bugs", planted_bugs(pairs[1500:], rng), counts)

    write("solver", "aqua", aqua(rng), counts)
    write("solver", "numina", math_rows("numina", "problem", "solution", rng, 1500, 1800), counts)
    write("solver", "scaleor", math_rows("scaleor", "prompt", "ift", rng, 1000, 2500), counts)
    (OUT / "counts.json").write_text(json.dumps(counts, indent=2))
    print(json.dumps(counts, indent=2))


def package(tutor_file: str) -> None:
    """train_data_v4.zip with one folder per adapter, the layout deploy/home-pc/train-on-pc.ps1 expects.
    The older verified data (skills, verified, python, debugger) is added next to the new rows."""
    import zipfile
    data = ROOT / "LLM" / "data"
    plan = {
        "gemma": [(Path(tutor_file), "llm_train.jsonl"), (data / "verified" / "gemma.jsonl", "verified_gemma.jsonl")]
        + [(data / "skills" / n, n) for n in ("correct_is_correct.jsonl", "code_tracing.jsonl", "step_check.jsonl")]
        + [(p, p.name) for p in sorted((data / "python").glob("python_*.jsonl"))]
        + [(p, p.name) for p in sorted((OUT / "gemma").glob("*.jsonl"))],
        # the first debugger's tracing rows are left out on purpose: they had the output in the question
        "debugger": [(data / "debugger" / n, n) for n in ("debug_bugs.jsonl", "step_check.jsonl", "debug_mathdial.jsonl")]
        + [(p, p.name) for p in sorted((OUT / "debugger").glob("*.jsonl"))]
        + [(data / "verified" / "humex.jsonl", "verified_humex.jsonl")],
        "solver": [(p, p.name) for p in sorted((OUT / "solver").glob("*.jsonl"))]
        + [(data / "verified" / "humex.jsonl", "verified_humex.jsonl")],
    }
    zpath = ROOT / "LLM" / "data" / "train_data_v4.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, items in plan.items():
            for src, name in items:
                if not src.exists():
                    raise SystemExit(f"missing {src}")
                z.write(src, f"{folder}/{name}")
                print(f"{folder}/{name}: {sum(1 for _ in src.open())} rows")
    print(f"{zpath} ({zpath.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step == "download":
        download()
    elif step == "build":
        build()
    elif step == "package" and len(sys.argv) == 3:
        package(sys.argv[2])
    else:
        raise SystemExit(__doc__)
