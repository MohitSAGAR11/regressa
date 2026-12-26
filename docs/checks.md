# Checks

Each check is one line under a case's `checks`. All of them can take:

- `at: retrieve`: check that step's output instead of the final answer
- `path: items.0.name`: check one part of a JSON output
- `name: mentions the deadline`: what to call it in the report

A case passes when all its checks pass.

## Text and numbers

```yaml
- equals: "refund"                 # any JSON; ignores spaces at the ends, not capitals
- contains: "30 days"              # ignores capitals
- contains: ["30 days", "shoes"]   # all of them
- not_contains: { text: "TODO", case_sensitive: true }
- regex: '\b\d+ days\b'
- number: { value: 42, tolerance: 0.5 }
```

Put quotes around text that looks like something else in YAML: `contains: "30"`.

## Structured output

```yaml
- json_schema:
    type: object
    required: [name, total]
    properties: { total: { type: number } }
```

## Lists

For search results, extracted fields or reported bugs:

```yaml
- items: { expected: ["within 30 days"], match: contains }
- items:
    expected: [{ file: src/cart.py, line: 12 }]
    optional: [{ file: src/cart.py, line: 30 }]     # counts neither way
    forbidden: [{ file: src/tax.py, line: 40 }]     # correct code that looks wrong
    match: { line: { within: 3 } }                  # exact by default, or contains
    min_recall: 1                                   # share of expected items found
    min_precision: 0.5                              # share of found items that were expected
```

Lists also give precision, recall and F1. Set `score: f1` in the config to let that decide instead of the share of runs that passed.

## Tool calls

```yaml
- tools: [search, book]
- tools:
    required: [search, { tool: book, args: { city: Pune } }]
    ordered: true
    forbidden: ["delete_*"]
    max_calls: 6
```

Every required entry needs its own call, so `[search, search]` means at least two. Tool calls come from the app's [trace file](apps.md#reporting-steps) or from [recorded model calls](apps.md#recording-model-calls). In the second case leave out `at`, because the app reports no steps.

## Your own script or function

```yaml
- command: node checks/grade.js                 # exit code 0 passes; output on stdin as JSON
- command: { run: "{python} -m pytest hidden-tests -o pythonpath={workspace}", seconds: 120 }
- python: checks/graders.py:is_polite           # is_polite(output, case_input) -> bool
```

A Python check can also return the reason it failed, as `(False, "too rude")`. Commands run in the project folder, and `{workspace}` is the folder of [files the app worked on](apps.md#files-for-a-case). They never receive your keys.

## A model as the judge

```yaml
- judge: "Does the answer avoid promising a refund?"
- judge: { question: "Does it answer what was asked?", context: true }   # also shows the input
```

It needs a model in the config, which should not be the one your app uses:

```yaml
app: { run: python app.py }
judge: { model: some-provider/some-model }
```

Prefer the other checks where they fit. A judge costs money and makes mistakes, so measure it before you rely on it:

```bash
regressa label        # you answer the same questions, without seeing the judge's verdict
regressa calibrate    # how often you agree, and how sure that number is
```

## After changing a check

`regressa rescore` applies today's checks to the answers of the last run, without running your app again.
