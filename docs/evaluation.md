# How the tools are evaluated

The question is whether a model answers questions about open data better with this server's five tools than with the portal's API offered as one tool. This page says how that is measured. **There is no result yet.** One model has been run on the [development questions](#development-runs); the held-out questions have not been run.

## What is compared

| Condition | What a model gets |
|---|---|
| `designed` | the five tools of this server |
| `passthrough` | one tool, `ckan_api(action, params)`, which returns the portal's raw JSON |
| `no_tools` | the question alone, to see whether it can be answered without the data |

Everything else is the same: the model and its settings, the system prompt, at most 8 tool calls, at most 4,000 characters shown of a result, and the [recorded copy](frozen-portal.md) of Toronto's portal behind both sets of tools. The description of `ckan_api` is written with the same care as those of the five tools: it shows a whole call for each step of the usual way and names the traps of the API. A call with `action` or a parameter in the wrong place is carried out if it can be read in one way only.

## Questions and scoring

There are 72 questions about 24 datasets, drawn at random: 18 to develop the tools with, 36 held out for the reported result, and 18 in reserve. They were written before the tools. [The rubric](../eval/questions/rubric.md) says what makes a question valid, which answers are accepted, and how a failed attempt is labelled. Code decides all of it, and no model takes part in scoring.

The questions were proposed by a language model, and a script recomputes every answer from the recorded data. No person has reviewed them yet. The held-out questions cannot be run until that has happened.

## What the tools allow

A scripted caller makes the calls a careful person would make for each development question. It goes through the same loop as a model. Both sets of tools allow all 18 questions to be answered (`eval/results/`). So a model that fails with either set does not fail because the answer is out of reach.

```
uv run python -m eval.harness.scripted --condition designed --snapshot eval/snapshot/toronto --out eval/results/designed-ceiling-development.json
```

## Running a model

The model runs in [Ollama](https://ollama.com) on the same machine and must be installed already; the command downloads nothing and refuses models that run in Ollama's cloud. It has been used with Ollama 0.40.25 and 0.40.26.

```
uv run python -m eval.harness.run --model NAME --condition designed --snapshot eval/snapshot/toronto --out eval/results/NAME-designed-development.jsonl
```

Each question is asked three times, with seeds 1 to 3. The file gets one line per attempt: whether it was right, why it failed, and what it took. It does not hold what the model wrote. That goes to `data/transcripts/`, which is not published. An interrupted run continues when the same command is given again. A seed does not bring a reply back: four attempts repeated with the same seed all went differently, so the three repeats are three samples. `--pilot dev-01 dev-04` asks only these questions, once. `--calls 12` allows 12 tool calls instead of 8; the file records the limit, and the report refuses conditions that were run with different ones.

## The report

```
uv run python -m eval.harness.report eval/results/NAME-*-development.jsonl --out eval/reports/development.md
```

The report is made from these files alone and comes out the same every time. It shows the questions answered under each condition, the difference with an interval and an exact paired test, every category and every question by itself, and all settings. It refuses a run that is not complete, a pilot, a second run of the same condition, and conditions that were not run with the same settings on the same code. It can only refuse what it is given; the `run` command does not start the same run twice in one directory.

## Development runs

`qwen3.5:9b` (Ollama's MLX build with `nvfp4` weights, thinking off) was asked all 18 development questions three times with each set of tools. A question counts as answered if at least two of the three answers are correct. After a run the failed attempts are read, and both sets of tools may be changed before the next one. Both get the same number of these rounds.

| Run | Changed before it | Designed tools | Passthrough baseline |
|---|---|---:|---:|
| [First run](../eval/reports/development.md), 25 December 2026 | | 18 of 18 | 10 of 18 |
| [Round 1](../eval/reports/development-round-1.md), 26 and 27 December 2026 | Baseline: an example of a whole call, and refusals that say what to correct. Designed tools: nothing. | 17 of 18 | 9 of 18 |

The difference is 8 questions in both runs, with a 95% interval from 4 to 12 and p = 0.008 in the exact paired test. Of the 54 attempts, 54 were correct with the designed tools and 28 with the baseline in the first run, and 51 and 26 in round 1.

No effect of the change to the baseline can be seen. The designed tools were the same in both runs and still lost three attempts, so differences of this size appear without any change to the tools.

This shows where the work stands and is not the result of the evaluation. No person has reviewed the questions, and it is one model on one machine. Five more things limit what it says:

- **The designed tools are at or near the ceiling.** These questions can hardly show whether a change makes the tools better, nor how large the difference is on harder questions. A pilot on six of them had already given 6 of 6 with the designed tools. The full run was made all the same, because the baseline had room and twelve questions had not been tried.
- **The baseline mostly ran out of calls.** That ended 22 of its 26 failed attempts in the first run and 18 of 28 in round 1. The scripted caller needs at most 5 of the 8 calls, with either set of tools, but the runs do not show how the model would do if it were allowed more.
- **One dataset has a trap that the baseline never gets past.** The record of "Parks Drinking Water Sources" lists eight old files before its table, and they name tables that no longer exist. In all nine attempts of each run the baseline asked for one of these, and it never saw the ID of the right table. The live portal answers "not found" for that table too. Without the three questions about this dataset the count is 15 of 15 against 10 of 15 in the first run (p = 0.06) and 15 of 15 against 9 of 15 in round 1 (p = 0.03).
- **Some calls failed on their form.** The model sometimes writes `action` inside `params`. In the first run `action` was missing or misplaced in three attempts, and the model got only the SDK's plain message about a missing field; two of them failed. In round 1 it did so in two attempts, 15 times in all, and was told each time where `action` belongs. It never corrected itself, and both failed.
- **The runs were interrupted.** In the first run the machine ran out of memory three times during one attempt with the baseline, which was made again. A first try of round 1 ended after 97 of 108 attempts, when the machine crashed and came back with a newer Ollama. The round was run again from the beginning, and only the new run counts; the 97 attempts had 49 of 54 correct with the designed tools and 24 of 43 with the baseline. The new run was stopped five times to leave memory to other programs, during two attempts with the designed tools, which were then made again. Long attempts are stopped more often and also fail more often, so up to two of the 51 correct attempts may be owed to this. No question's result is, because the other two attempts at it were correct. The report counts restarts only within one start of the command, so it shows none.
