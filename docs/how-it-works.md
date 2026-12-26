# How it works

## A run

1. Each version is checked out into its own folder with `git worktree`, so your working copy is never touched. The folder is in your user cache and not inside the project, where an old version could find the packages of the new one. `app.setup` runs once per version and is reused for the same commit. `regressa clean` deletes these folders, and `$REGRESSA_CACHE` moves them.
2. Cases and checks always come from your current checkout. Both versions are marked by the same rules.
3. Old and new runs take turns. If the model API slows down halfway, it hits both.
4. Every result is saved as it arrives, in SQLite under `.regressa/`. A stopped run continues with `--resume`. It stops by itself at a limit, or when 8 runs in a row hit an outage, such as a wrong key.

A rate limit is not a wrong answer. Runs that hit an outage are kept apart from failed ones and left out of the score, and the result always says how many. The verdict is INVALID, unless the rest already shows a clear drop, when:

- more than 10% of the planned runs could not be used or never ran
- more than 10% of the cases, or any `must_pass` case, have no usable run
- a version crashed every time, because two broken setups would otherwise look equally good
- a replay misses any recording, because a changed prompt is the very thing it would leave out

## Did it get worse?

The score is the average over cases of how often each case passed. A lower score can be luck in two ways:

- **Which cases you happened to write.** Regressa redraws whole cases at random, 10,000 times, and looks at how much the change moves. Repeated runs of one case stay together. They are not independent, and treating them as if they were makes a result look more certain than it is.
- **How the model's randomness fell.** It shuffles the labels "old" and "new" within each case, and looks at how large a change that alone can produce.

At each end, the reported interval takes the wider of the two. FAIL needs the whole interval to be below zero, or below `-allowed_drop`, so neither kind of luck explains the drop.

## Which step?

Every run is reduced to the first step it failed at. A step's pass rate counts only the runs that got through all earlier steps. The first step whose rate clearly fell gets the blame.

Checking several steps gives luck several chances, so each step is held to a stricter level: 5% divided by the number of steps.

## How well does it work?

Measured on simulated apps, where the truth is known: 2,000 simulated comparisons per number, 3 runs per case unless noted.

**Nothing changed. How often does it wrongly say FAIL?** The aim is under 5%.

| Cases | Pass rate 50% | 80% | 95% |
|---|---|---|---|
| 3 | 1.0% | 0.1% | 0.0% |
| 8 | 1.1% | 1.0% | 0.1% |
| 20 | 2.1% | 1.7% | 0.7% |
| 50 | 2.0% | 1.2% | 1.1% |

When a change helps as many cases as it hurts, the average stays the same, and it says FAIL in at most 3.5% of comparisons.

**The pass rate drops 30 points, with 30 cases. How often does it say FAIL?** The aim is over 90%.

| How it breaks | Pass rate 50% | 80% | 95% |
|---|---|---|---|
| Every case a bit worse | 98.5% | 98.2% | 100% |
| Some cases break completely | 95.0% | 90.0% | 96.5% |

**One of three steps drops 30 points. How often does it name the right one?**

| Cases, and pass rate of each step | First step | Second | Third |
|---|---|---|---|
| 30 cases, 95% | 99.7% | 99.3% | 98.9% |
| 30 cases, 80% | 95.8% | 86.0% | 73.2% |
| 20 cases, 90% | 90.1% | 84.8% | 79.8% |
| 12 cases, 90% | 62.3% | 56.4% | 49.5% |

Nearly all misses are "no step clearly fell". It named an earlier step than the broken one in at most 1.1% of comparisons, and a later one in at most 0.1%. Later steps are harder because fewer runs reach them.

Run `uv run python tests/unit/test_analysis_simulation.py` to get these tables again.

## Limits

- **Few cases find only large drops.** Every report states the smallest drop its cases could usually catch. For three steps, aim for 30 cases.
- **It can point too late.** If a change makes an early step's output worse in a way its checks do not notice, the drop shows up at a later step.
- **One verdict per run and step.** If a case has two planted bugs and the first step misses one, a later step that loses the other is not counted. Small cases that test one thing find more.
- **Flaky `must_pass` cases cause false alarms.** An unchanged case that passes only half the time still triggers one in about 1 of 16 comparisons. Use `must_pass` only for cases that always pass.
- **Your cases decide what counts as quality.** A drop on something no case covers is not seen.
- **Intervals are approximate.** In these simulations the 95% interval held the true change 90% to 97% of the time, least often with 5 cases. If only a rare kind of case breaks, a small set may not contain one at all.
