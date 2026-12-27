# Regressa

**Find out if a change made your AI app worse, and which step broke.**

<p align="center">
  <a href="https://cdn.jsdelivr.net/gh/MohitSAGAR11/regressa@39f9ca03d0d6af35d237a4ec3a60a76af8e6c8ab/docs/demo.mp4">
    <img src="docs/demo.gif" alt="Animated demo. A customer asks a shop assistant how many days they have to return shoes, and it answers with delivery prices. The old version got this right. Regressa runs 15 questions three times on each version: 43 of 45 runs were right before, 12 of 45 are now. Its report shows that the rerank step broke, and the code change behind it says: shorter pages first, so answers are quicker to read." width="800">
  </a>
  <br>
  <sub><a href="https://cdn.jsdelivr.net/gh/MohitSAGAR11/regressa@39f9ca03d0d6af35d237a4ec3a60a76af8e6c8ab/docs/demo.mp4"><b>Watch it with sound</b></a> (22 seconds)</sub>
</p>

You change a prompt, a model or some code. Some answers get better, some get worse, and the same question can get a different answer every time you ask. Regressa runs the old and the new version of your app on the same cases, several times each, and tells you whether quality really dropped and where.

```
FAIL: The new version is worse.

Where      `rerank` passed 45 of 45 runs before and 12 of 45 now, counting only
           runs where `retrieve` passed.
Example    case return-window now fails contains: within 30 days: does not
           contain "within 30 days"
Score      pass rate 97.8 -> 26.7, -71.1 points (95% interval -93.3 to -44.4)
Lost       11 of 15 cases: return-window, refund-time, express, nepal, gift-
           card, cash, exchange, points, sunday, leather and 1 more
```

That is real output from the bundled demo, the same one as in the video. Its answers are partly random, like a real model's, so the numbers differ a little from run to run.

## Try it

The demo runs offline and needs no API key. You need Git and [uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/MohitSAGAR11/regressa
regressa demo            # or: regressa demo support, regressa demo agent
```

## Use it on your app

It works with any language, through a command, a web address or a Python function.

```bash
cd your-project
regressa init            # asks how to run your app, writes a config and 3 sample cases
regressa run             # tests the code as it is now
regressa compare main    # compares it with another branch, tag or commit
```

`regressa.yaml` says how to run the app:

```yaml
app:
  setup: npm ci                    # run once in each version that is checked out
  run: node src/ask.js             # gets the case input as JSON on stdin, prints the answer
  env: [OPENROUTER_API_KEY]        # variables the app needs; their values are never stored
steps: [retrieve, rerank, answer]  # optional, see below
cases: cases/*.yaml
trials: 3                          # runs per case and version
```

A case is an input and what must be true of the result:

```yaml
- id: refund-window
  input: { question: "How long do I have to return shoes?" }
  must_pass: true
  checks:
    - { at: retrieve, contains: "within 30 days" }
    - { at: answer, contains: "30 days" }
    - { at: answer, judge: "Does the answer avoid promising a refund?" }
```

[Connecting your app](docs/apps.md) covers servers, Python functions, files, and recording model calls. [Checks](docs/checks.md) lists every kind of check.

## Which step broke

Tell Regressa what each step produced, by adding a line of JSON to the file named in `$REGRESSA_TRACE`. No library is needed:

```python
def report(step, output):
    if path := os.environ.get("REGRESSA_TRACE"):
        with open(path, "a", encoding="utf-8") as trace:
            trace.write(json.dumps({"step": step, "output": output}) + "\n")
```

Each step is then judged only on the runs where the steps before it passed. If retrieval lost the right passage, the answer step does not get the blame. Without steps, Regressa still compares the final answers.

It shows where quality dropped, not why. If no step clearly fell, it says so.

## The verdict

| Result | When | Exit code |
|---|---|---|
| **FAIL** | The whole 95% interval of the change is below `-allowed_drop`, or a `must_pass` case that used to pass now fails every time | 1 |
| **WARN** | The score fell, but that could be chance | 0 |
| **PASS** | Anything else | 0 |
| **INVALID** | Too little of it worked to tell: over 10% of the runs were lost to outages, or the app only crashed | 2 |

Exit code 3 means that something is set up wrong. One score decides. The report also gives the smallest drop your cases could have caught, because "no drop found" on ten cases does not mean there is none.

## Can you trust it?

It was measured on simulated apps, where the right verdict is known, with 2,000 comparisons for each number:

| Situation | Result |
|---|---|
| Nothing changed | wrongly says FAIL in 2.1% of comparisons at most |
| The pass rate drops 30 points, with 30 cases | says FAIL in 90.0% to 100% |
| One of three steps drops 30 points, with 30 cases | names the right step in 73.2% to 99.7% |

It does best when the app usually passes, and worst at naming the last step of an unsteady one. [How it works](docs/how-it-works.md) has the full tables and explains the statistics.

## In pull requests

```yaml
on: pull_request
permissions: { contents: read }
jobs:
  regressa:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: MohitSAGAR11/regressa@main
        env: { OPENROUTER_API_KEY: "${{ secrets.OPENROUTER_API_KEY }}" }
```

This compares the pull request with its base branch, writes a summary, attaches the HTML report, and fails the job if the app got worse. Pull requests from forks get no secrets, so they run from [recordings](docs/apps.md#recording-model-calls).

## Is this the right tool?

Comparing versions of an AI app is not a new idea, and these may suit you better:

- [ARCI](https://github.com/ajaysurya1221/agent-reliability-ci) also compares two versions statistically, for any language, with a GitHub Action. Choose it if you already have your own pass/fail tests and want its extra controls around the verdict.
- [promptfoo](https://github.com/promptfoo/promptfoo) is for trying prompts and models side by side, and for security testing.
- [DeepEval](https://github.com/confident-ai/deepeval) has many ready-made metrics, and can score single components.
- [Inspect AI](https://github.com/UKGovernmentBEIS/inspect_ai) is for serious benchmarks of models and agents.

Choose Regressa when you want to know **which step** of your own app got worse, with checks included, on Windows too, and in one HTML file you can send to someone.

## Safety

- `regressa.yaml` and case files run commands. Only use ones you trust, as with any test suite.
- By default the app runs on your machine with your rights, in its own process. `docker:` runs commands in a container with limits, which is still weaker than a virtual machine.
- The app sees basic system variables and those listed in `env`. Their values are removed from everything that is stored, but values under `set`, `--base-env` and `--candidate-env` are not secret and show up in the report. Look through a report before you publish it: it also contains your cases and your app's answers.

## Development

```bash
uv sync
uv run pytest -m "not docker"
uv run ruff check . && uv run mypy
cd report-ui && npm ci && npm run build    # rebuilds the report page
```

MIT licensed.
