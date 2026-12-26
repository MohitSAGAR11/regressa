# Connecting your app

Regressa needs one way to send your app a case and get an answer back.

## A command

The case input arrives as JSON on stdin. Whatever the command prints is the answer. If it is JSON, checks can look inside it.

```yaml
app:
  setup: npm ci
  run: node src/ask.js
```

Exit code 0 means it worked. Exit code 75 means "an outage, not my fault", such as a rate limit. Those runs are left out of the score and `--resume` repeats them. Any other code is a failure.

## A server

```yaml
app:
  start: npm start -- --port {port}
  url: http://localhost:{port}/ask
```

Regressa starts one server per version on a free port, then sends each case as a POST with a JSON body. Leave out `start` if something else runs the server: `regressa run` can then test it, but there is only one version of it, so `compare` and `record:` need `start`. Status 429, 502, 503 and 504 count as an outage.

## A Python function

```yaml
app:
  function: myapp.main:ask
  python: .venv/bin/python    # optional: the Python that has your packages
```

It is called with the case input and returns text or JSON data. It can be `async`.

## Variables

`env` passes variables on from your shell. Regressa treats their values as secret and blanks them out in everything it stores, so use `set` for ordinary values such as a model's name:

```yaml
app:
  run: python app.py
  env: [OPENROUTER_API_KEY]
  set: { MODEL: some-provider/some-model }
```

## Placeholders

| In a command | Becomes |
|---|---|
| `{port}` | A free port, for `start` and `url` |
| `{version}` | The folder of the version being tested |
| `{project}` | The folder of `regressa.yaml` in your current checkout, for both versions |
| `{python}` | `app.python`, or the Python that runs Regressa |

Use `{project}` for a script that must be the same for both versions, such as an adapter that the old commit does not have. Keep such a script in a folder of its own, like `evals/`, and let it load the app from the working folder. Python and Node look beside a script first, so an adapter next to the app's code would load today's code for both versions.

## Python packages

Regressa puts the version's folder and its `src` first on `PYTHONPATH`, so an editable install of your package does not hide the old code. In a repository with several packages, add the others yourself:

```yaml
app:
  function: shop.main:ask
  set: { PYTHONPATH: packages/shop/src }
```

A `function` that still loads code from your current checkout stops the run with an error. A command cannot be checked that way, so if both versions score exactly the same, make sure that it really ran the old code.

## Reporting steps

List the steps in order in the config, and have the app append one line of JSON per step to the file named in `$REGRESSA_TRACE`:

```json
{"step": "retrieve", "output": ["passage one", "passage two"]}
```

The variable is not set outside Regressa, so the app can skip this in production. In JavaScript:

```js
import { appendFileSync } from "node:fs";
const report = (step, output) =>
  process.env.REGRESSA_TRACE &&
  appendFileSync(process.env.REGRESSA_TRACE, JSON.stringify({ step, output }) + "\n");
```

A server handles many cases at once, so there the file's path comes with each request, in the `X-Regressa-Trace` header.

The same file takes three other kinds of line:

```json
{"tool": "search", "args": {"query": "returns"}, "result": "..."}
{"usage": {"input_tokens": 900, "output_tokens": 120, "usd": 0.0004}}
{"error": "model overloaded", "retryable": true}
```

`tool` lines are for the `tools` check, `usage` for the cost in the report, and a retryable `error` marks the run as an outage. `max_requests` and `max_usd` also apply to usage reported this way, checked after each run. The last step's output is the final answer, so you do not need to report that one.

## Files for a case

An app that edits files, such as a coding agent, gets a fresh copy of a folder for every run:

```yaml
- id: fix-rounding
  input: "Prices are rounded down. Fix it."
  workspace: workspaces/rounding
  checks:
    - command: "{python} -m pytest hidden-tests/rounding -o pythonpath={workspace}"
```

The path of the copy is in `$REGRESSA_WORKSPACE`, or in the `X-Regressa-Workspace` header for a server. Checks run in your project folder and get the same path as `{workspace}`, so hidden tests stay where the app does not see them. Tests that import what a model wrote also run it, on your machine and with your rights.

## Comparing settings instead of code

The same version can run twice with different variables, for example to try another model. These values are not secret and show up in the report:

```bash
regressa compare main main --base-env MODEL=small --candidate-env MODEL=large
```

## Recording model calls

If the app talks to an API like OpenAI's and lets you change the address, Regressa can sit in between:

```yaml
app: { run: python app.py }
record:
  upstream: https://openrouter.ai/api/v1
  key_env: OPENROUTER_API_KEY      # only Regressa reads this; do not list it under app.env
  base_url_env: OPENAI_BASE_URL    # set for the app
  token_env: OPENAI_API_KEY        # set for the app, to a throwaway token
limits: { max_requests: 500, max_usd: 1 }
```

You get the tokens, cost and tool calls of every run without changing the app, and hard limits on spending. The judge's own calls have a separate limit of the same number.

Answers are saved in `regressa-recordings/`. Commit that folder, and `--replay` repeats a run for free with no key. A changed prompt has no recording, so it needs a live run, and a replay without it is INVALID. The key and the values of `app.env` are removed, but recordings contain your prompts and the model's answers, so read them before you publish them.

## Docker

```yaml
app: { run: python agent.py }
docker: { image: "python:3.13-slim", memory_mb: 512, cpus: 1, network: false }
```

Runs each trial in a new container, as a user without special rights, with limits on memory, CPU, processes and time. Use it for agents that run code they wrote. The version's files are copied in, except `.git` and `.env` files, and `app.setup` runs outside the container. `network: false` also cuts off the model, so it only suits apps that work offline. Recording from inside a container needs Docker Desktop for now.
