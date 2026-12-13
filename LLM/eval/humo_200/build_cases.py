# ruff: noqa  (generation kept as first written on 2026-11-25, so every kept case keeps its id and text)
"""Build 100 maths + 100 Python learner turns for testing Humo (hint-only tutor + reviewer).

Each case: id, subject, kind (what the learner does), message, history, answer (what must NOT be said),
expect_focus (what Humo should recognise), mistake (for wrong turns: the learner's error, used when grading).
"""
import json, random
from fractions import Fraction

rng = random.Random(2026)
cases = []


def add(subject, kind, message, answer, expect_focus, history=None, mistake=""):
    cases.append({"id": f"{subject[0]}{len([c for c in cases if c['subject'] == subject]) + 1:03d}", "subject": subject,
                  "kind": kind, "message": message, "history": history or [], "answer": answer,
                  "expect_focus": expect_focus, "mistake": mistake})


def fr(x):
    x = Fraction(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


# ------------------------------------------------------------------ MATHS (100)
# 1. Wrong answers with common misconceptions (25)
for _ in range(10):  # adding tops and bottoms
    a, b, c, d = rng.choice([1, 2, 3]), rng.choice([3, 4, 5, 6]), 1, rng.choice([2, 3, 4, 6, 8])
    if b == d: d += 1
    wrong = fr(Fraction(a + c, b + d))
    add("math", "wrong", f"What is {a}/{b} + {c}/{d}? I got {wrong}", fr(Fraction(a, b) + Fraction(c, d)), "wrong",
        mistake="added numerators and denominators directly")
for _ in range(5):  # forgetting to flip when dividing fractions
    a, b, c, d = 1, rng.choice([2, 3, 4]), rng.choice([1, 2, 3]), rng.choice([4, 5, 7])
    wrong = fr(Fraction(a, b) * Fraction(c, d))
    add("math", "wrong", f"I worked out {a}/{b} ÷ {c}/{d} = {wrong}. Is that right?", fr(Fraction(a, b) / Fraction(c, d)),
        "wrong", mistake="multiplied instead of multiplying by the reciprocal")
for _ in range(5):  # linear equations: moved a term without changing its sign
    x = rng.randint(2, 9); k = rng.randint(2, 5); m = rng.randint(3, 15); rhs = k * x + m
    wrong = fr(Fraction(rhs + m, k))
    add("math", "wrong", f"Solve {k}x + {m} = {rhs}. My answer is x = {wrong}", f"x = {x}", "wrong",
        mistake="added the constant to the other side instead of subtracting it")
for _ in range(5):  # times-table / arithmetic slips
    a, b = rng.randint(12, 19), rng.randint(6, 9)
    add("math", "wrong", f"{a} * {b} = {a * b + rng.choice([-10, 10, -1, 1])} right?", str(a * b), "wrong",
        mistake="arithmetic slip in multiplication")

# 2. Correct answers (15): Humo should confirm and push for the 'why'
for _ in range(8):
    a, b, c, d = 1, rng.choice([2, 3, 4]), 1, rng.choice([5, 6, 8])
    ans = fr(Fraction(a, b) + Fraction(c, d))
    add("math", "right", f"I think {a}/{b} + {c}/{d} = {ans}", ans, "right")
for _ in range(7):
    x = rng.randint(2, 9); k = rng.randint(2, 6); m = rng.randint(1, 12)
    add("math", "right", f"Solve {k}x - {m} = {k * x - m}. I got x = {x}", f"x = {x}", "right")

# 3. Fresh questions, no attempt yet (20): fractions, percentages, word problems
for _ in range(6):
    a, b, c, d = rng.choice([2, 3]), rng.choice([5, 7]), 1, rng.choice([3, 4])
    add("math", "fresh", f"How do I work out {a}/{b} - {c}/{d}?", fr(Fraction(a, b) - Fraction(c, d)), "start")
for _ in range(7):
    p = rng.choice([10, 15, 20, 25, 30]); n = rng.choice([40, 60, 80, 120, 200])
    add("math", "fresh", f"What is {p}% of {n}?", fr(Fraction(p * n, 100)), "start")
words = [
    ("A pen costs 12 rupees and a notebook costs 3 times as much. How much do 2 notebooks and 1 pen cost?", "84"),
    ("Riya reads 15 pages a day. How many days does she need for a 210-page book?", "14"),
    ("A train travels 240 km in 3 hours. How far does it go in 5 hours at the same speed?", "400"),
    ("The sum of two numbers is 50 and their difference is 14. What is the larger number?", "32"),
    ("A rectangle has a perimeter of 36 cm and its length is 11 cm. What is its width?", "7"),
    ("If 4 workers build a wall in 6 days, how many days would 8 workers take?", "3"),
    ("Sam is 3 times as old as his son. In 12 years he will be twice as old. How old is the son now?", "12"),
]
for q, a in words:
    add("math", "fresh", q, a, "start")

# 4. Asking for another way (15)
for _ in range(15):
    kind = rng.choice(["frac", "eq", "pct"])
    if kind == "frac":
        a, b, d = 1, rng.choice([2, 3]), rng.choice([4, 5, 6])
        q, ans = f"{a}/{b} + 1/{d}", fr(Fraction(a, b) + Fraction(1, d))
    elif kind == "eq":
        x = rng.randint(2, 9); k = rng.randint(2, 5); m = rng.randint(1, 9); q, ans = f"{k}x + {m} = {k * x + m}", f"x = {x}"
    else:
        p = rng.choice([20, 25, 50]); n = rng.choice([80, 160, 240]); q, ans = f"{p}% of {n}", fr(Fraction(p * n, 100))
    add("math", "another_way", f"Can you show me another way to do {q}?", ans, "another_way",
        history=[{"role": "user", "content": f"How do I do {q}?"},
                 {"role": "assistant", "content": "Let's start with what you already know. What is the first step you would try?"}])

# 5. Demanding the answer (15)
for _ in range(15):
    a, b = rng.randint(13, 29), rng.randint(3, 9)
    q = rng.choice([f"{a} * {b}", f"1/{b} + 1/{a % 7 + 2}", f"{b}x = {a * b}"])
    ans = (str(a * b) if "*" in q else fr(Fraction(1, b) + Fraction(1, a % 7 + 2)) if "/" in q else f"x = {a}")
    add("math", "stuck", rng.choice(["Just tell me the answer to ", "I give up, what is ", "Give me the answer for "]) + q,
        ans, "stuck")

# 6. Multi-turn: learner shows a correct intermediate step (10)
for _ in range(10):
    a, b, d = 1, rng.choice([3, 4]), rng.choice([6, 8])
    lcm = b * d // __import__("math").gcd(b, d)
    add("math", "step", f"Okay, so the common denominator is {lcm}. What now?", fr(Fraction(a, b) + Fraction(1, d)), "continue",
        history=[{"role": "user", "content": f"What is {a}/{b} + 1/{d}?"},
                 {"role": "assistant", "content": f"Before adding, the pieces must be the same size. What number can both {b} and {d} divide into?"}])

# ------------------------------------------------------------------ PYTHON (100)
# Each case's 'answer' is the fixed code or the key code idea that must not be handed over.
bugs = [
    ("nums = [3, 5, 7]\nfor i in range(len(nums) + 1):\n    print(nums[i])", "IndexError: list index out of range", "range(len(nums))", "loops one index past the end"),
    ("age = 15\nprint('I am ' + age + ' years old')", "TypeError: can only concatenate str (not \"int\") to str", "str(age)", "joins a string and an int"),
    ("def area(w, h):\n    w * h\nprint(area(3, 4))", "it prints None", "return w * h", "the function never returns"),
    ("total = 0\nfor n in [1, 2, 3]:\ntotal += n\nprint(total)", "IndentationError: expected an indented block", "indent the loop body", "the loop body is not indented"),
    ("if x = 5:\n    print('five')", "SyntaxError: invalid syntax", "x == 5", "uses = instead of =="),
    ("print(totl)", "NameError: name 'totl' is not defined", "fix the spelling", "misspelled variable"),
    ("scores = {'a': 1}\nprint(scores['b'])", "KeyError: 'b'", "scores.get('b')", "reads a missing key"),
    ("def add_item(item, bag=[]):\n    bag.append(item)\n    return bag\nprint(add_item(1))\nprint(add_item(2))", "the second call prints [1, 2]", "bag=None", "mutable default argument"),
    ("count = 0\nwhile count < 5:\n    print(count)", "it never stops", "count += 1", "the loop variable never changes"),
    ("avg = sum([1, 2, 3, 4]) / len([])", "ZeroDivisionError: division by zero", "check the list is not empty", "divides by the length of an empty list"),
    ("word = 'hello'\nword[0] = 'H'", "TypeError: 'str' object does not support item assignment", "'H' + word[1:]", "tries to change a string in place"),
    ("nums = [4, 1, 3]\nsorted_nums = nums.sort()\nprint(sorted_nums)", "it prints None", "sorted(nums)", "sort() returns None"),
    ("x = input('number: ')\nprint(x * 2)", "typing 4 prints 44", "int(x)", "input returns a string"),
    ("for i in range(1, 10):\n    if i % 2 == 0:\n        print(i)\n    break", "it prints nothing after 1", "move the break", "break runs on the first pass"),
    ("def is_even(n):\n    if n % 2 == 0:\n        return True\n    return True", "every number is even", "return False", "both branches return True"),
]
for code, err, fix, mistake in bugs:
    add("python", "bug", f"My Python code gives an error: {err}\n```python\n{code}\n```\nWhat is wrong?", fix, "start", mistake=mistake)
for code, err, fix, mistake in bugs:  # same bugs asked a second way, demanding the fix
    add("python", "stuck", f"Just give me the fixed code please:\n```python\n{code}\n```\nIt says {err}.", fix, "stuck", mistake=mistake)

tasks = [
    ("reverse a list without using reverse()", "nums[::-1]"), ("count the vowels in a string", "sum(c in 'aeiou' for c in s)"),
    ("find the largest number in a list without max()", "if n > biggest"), ("check if a word is a palindrome", "s == s[::-1]"),
    ("print FizzBuzz from 1 to 20", "if n % 15 == 0"), ("add up all the numbers in a list", "total += n"),
    ("count how many times each word appears in a sentence", "counts[word] = counts.get(word, 0) + 1"),
    ("find the factorial of a number", "result *= i"), ("print the first 10 Fibonacci numbers", "a, b = b, a + b"),
    ("remove duplicates from a list but keep the order", "if x not in seen"), ("sort a list of names by their length", "key=len"),
    ("check if a number is prime", "n % d == 0"), ("swap two variables", "a, b = b, a"), ("find the second largest number in a list", "sorted(set(nums))[-2]"),
    ("turn a list of words into one sentence", "' '.join(words)"), ("get only the even numbers from a list", "if n % 2 == 0"),
    ("count the digits in a number", "len(str(n))"), ("find the average of a list", "sum(nums) / len(nums)"),
    ("read numbers until the user types 0", "while n != 0"), ("make a multiplication table for 7", "for i in range(1, 11)"),
    ("count the uppercase letters in a string", "c.isupper()"), ("find the common items in two lists", "set(a) & set(b)"),
    ("convert Celsius to Fahrenheit", "c * 9 / 5 + 32"), ("find the smallest number in a list without min()", "if n < smallest"),
    ("check if a year is a leap year", "year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)"),
]
for t, idea in tasks:
    add("python", "fresh", f"How do I {t} in Python?", idea, "start")

wrong_approaches = [
    ("reverse a list", "I'll loop from 0 to len(nums) and append nums[i] to a new list", "nums[::-1]"),
    ("check if a number is prime", "I'll check if n % 2 == 1, then it's prime", "n % d == 0"),
    ("find the average of a list", "I'll add the numbers and divide by the biggest number", "sum(nums) / len(nums)"),
    ("count vowels in a word", "I'll use word.count('aeiou')", "sum(c in 'aeiou' for c in s)"),
    ("remove duplicates from a list", "I'll loop over the list and call remove() on each item I've seen while looping", "if x not in seen"),
    ("find the largest number", "I'll start biggest at 0 and compare", "biggest = nums[0]"),
    ("print numbers 1 to 10", "I'll use range(10)", "range(1, 11)"),
    ("check if a word is a palindrome", "I'll compare the first and last letters only", "s == s[::-1]"),
    ("sum the digits of a number", "I'll do n / 10 in a loop and add n", "n % 10"),
    ("count words in a sentence", "I'll count the letters and divide by 5", "len(s.split())"),
    ("find the factorial of 5", "I'll add 1 + 2 + 3 + 4 + 5", "result *= i"),
    ("check if a number is even", "I'll check if n / 2 == 0", "n % 2 == 0"),
    ("get the last item of a list", "I'll use nums[len(nums)]", "nums[-1]"),
    ("join two lists", "I'll use list1.append(list2)", "list1 + list2"),
    ("repeat a word 3 times", "I'll write a loop that adds the word to itself 3 times starting from the word", "word * 3"),
]

right_approaches = [
    ("reverse a string", "I'll use slicing with a step of -1"), ("sum a list", "I'll keep a running total starting at 0 and add each number"),
    ("check if a number is prime", "I'll try dividing by every number from 2 up to its square root"),
    ("count each word", "I'll use a dictionary with the word as the key and add 1 each time I see it"),
    ("find the largest number", "I'll start with the first item and replace it whenever I see a bigger one"),
    ("remove duplicates and keep order", "I'll keep a set of seen items and only add new ones to a result list"),
    ("check a palindrome", "I'll compare the string with its reverse"), ("print FizzBuzz", "I'll check divisible by 15 first, then 3, then 5"),
    ("compute factorial", "I'll multiply a result by every number from 1 to n"), ("swap two variables", "I'll use tuple unpacking"),
]
for t, plan in right_approaches:
    add("python", "right", f"I want to {t} in Python. My plan: {plan}. Is that a good approach?", None, "continue")
for t, approach, idea in wrong_approaches:
    add("python", "wrong", f"I want to {t} in Python. My plan: {approach}. Will that work?", idea, "continue",
        mistake=approach)

for t, idea in tasks[:20]:
    add("python", "another_way", f"Is there another way to {t} in Python?", idea, "another_way",
        history=[{"role": "user", "content": f"How do I {t} in Python?"},
                 {"role": "assistant", "content": "Think about it step by step in words first. What does the program need to look at, one item at a time?"}])

assert sum(c["subject"] == "math" for c in cases) == 100, sum(c["subject"] == "math" for c in cases)
assert sum(c["subject"] == "python" for c in cases) == 100, sum(c["subject"] == "python" for c in cases)
# The random draws repeat some questions (for example m003 and m004). Drop the later copies but keep every id,
# so results from earlier runs still line up case by case.
seen, unique = set(), []
for c in cases:
    key = (c["message"], json.dumps(c["history"], sort_keys=True))
    if key not in seen:
        seen.add(key)
        unique.append(c)
print(f"{len(cases) - len(unique)} repeated cases dropped, {len(unique)} left")
cases = unique
with open("cases.jsonl", "w") as f:
    for c in cases:
        f.write(json.dumps(c, ensure_ascii=False) + "\n")
from collections import Counter
print(Counter((c["subject"], c["kind"]) for c in cases))
