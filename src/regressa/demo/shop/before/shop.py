"""A shop assistant that answers from its policy pages: retrieve, rerank, answer.

`write_answer` stands in for a language model. Like one, it does not always do
the same thing: about one time in thirty it wanders off.
"""

import json
import os
import random
import re
from pathlib import Path

PAGES = json.loads((Path(__file__).parent / "pages.json").read_text(encoding="utf-8"))
COMMON = set("a an and are can do does for how i if in is it my of on or the to we what when will you your".split())


def words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in COMMON}


def retrieve(question, size=5):
    wanted = words(question)
    return sorted(PAGES, key=lambda page: -len(wanted & words(page)))[:size]


def rerank(question, pages, keep=2):
    wanted = words(question)

    def closeness(page):
        return len(wanted & words(page)) / len(words(page))

    return sorted(pages, key=closeness, reverse=True)[:keep]


def write_answer(question, pages):
    if random.random() < 1 / 30:
        return "Please contact our support team."
    return " ".join(pages)


def report(step, output):
    """Tell Regressa what this step produced. Does nothing in production."""
    if path := os.environ.get("REGRESSA_TRACE"):
        with open(path, "a", encoding="utf-8") as trace:
            trace.write(json.dumps({"step": step, "output": output}) + "\n")


def ask(case):
    question = case["question"]
    found = retrieve(question)
    report("retrieve", found)
    best = rerank(question, found)
    report("rerank", best)
    return write_answer(question, best)
