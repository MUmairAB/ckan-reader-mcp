# How the tools are evaluated

The question is whether a model answers questions about open data better with this server's five tools than with the portal's API offered as one tool. This page says how that is measured. **There is no result yet.** One model has been run on the [development questions](#the-first-development-run); the held-out questions have not been run.

## What is compared

| Condition | What a model gets |
|---|---|
| `designed` | the five tools of this server |
| `passthrough` | one tool, `ckan_api(action, params)`, which returns the portal's raw JSON |
| `no_tools` | the question alone, to see whether it can be answered without the data |

Everything else is the same: the model and its settings, the system prompt, at most 8 tool calls, at most 4,000 characters shown of a result, and the [recorded copy](frozen-portal.md) of Toronto's portal behind both sets of tools. The description of `ckan_api` is written with the same care as those of the five tools, and names the traps of the API.

## Questions and scoring

There are 72 questions about 24 datasets, drawn at random: 18 to develop the tools with, 36 held out for the reported result, and 18 in reserve. They were written before the tools. [The rubric](../eval/questions/rubric.md) says what makes a question valid, which answers are accepted, and how a failed attempt is labelled. Code decides all of it, and no model takes part in scoring.

The questions were proposed by a language model, and a script recomputes every answer from the recorded data. No person has reviewed them yet. The held-out questions cannot be run until that has happened.

## What the tools allow

A scripted caller makes the calls a careful person would make for each development question. It goes through the same loop as a model. Both sets of tools allow all 18 questions to be answered (`eval/results/`). So a model that fails with either set does not fail because the answer is out of reach.

```
uv run python -m eval.harness.scripted --condition designed --snapshot eval/snapshot/toronto --out eval/results/designed-ceiling-development.json
```

## Running a model

The model runs in [Ollama](https://ollama.com) on the same machine and must be installed already; the command downloads nothing and refuses models that run in Ollama's cloud. It was written for Ollama 0.40.25.

```
uv run python -m eval.harness.run --model NAME --condition designed --snapshot eval/snapshot/toronto --out eval/results/NAME-designed-development.jsonl
```

Each question is asked three times, with seeds 1 to 3. The file gets one line per attempt: whether it was right, why it failed, and what it took. It does not hold what the model wrote. That goes to `data/transcripts/`, which is not published. An interrupted run continues when the same command is given again. A seed does not bring a reply back: four attempts repeated with the same seed all went differently, so the three repeats are three samples. `--pilot dev-01 dev-04` asks only these questions, once.

## The report

```
uv run python -m eval.harness.report eval/results/NAME-*-development.jsonl --out eval/reports/development.md
```

The report is made from these files alone and comes out the same every time. It shows the questions answered under each condition, the difference with an interval and an exact paired test, every category and every question by itself, and all settings. It refuses a run that is not complete, a pilot, a second run of the same condition, and conditions that were not run with the same settings on the same code. It can only refuse what it is given; the `run` command does not start the same run twice in one directory.

## The first development run

On 25 December 2026, `qwen3.5:9b` (Ollama's MLX build with `nvfp4` weights, thinking off) was asked all 18 development questions three times with each set of tools. A question counts as answered if at least two of the three answers are correct.

| | Designed tools | Passthrough baseline |
|---|---:|---:|
| Questions answered | 18 of 18 | 10 of 18 |
| Correct attempts | 54 of 54 | 28 of 54 |

The difference is 8 questions, with a 95% interval from 4 to 12 and p = 0.008 in the exact paired test. [The report](../eval/reports/development.md) has every question, category and setting.

This shows where the work stands and is not the result of the evaluation. No person has reviewed the questions, and it is one model on one machine. Five more things limit what it says:

- **The designed tools have reached the ceiling.** These questions cannot show whether a change makes the tools better, nor how large the difference is on harder questions. A pilot on six of them had already given 6 of 6 with the designed tools. The full run was made all the same, because the baseline had room and twelve questions had not been tried.
- **The baseline mostly ran out of calls.** That ended 22 of its 26 failed attempts. The scripted caller needs at most 5 of the 8 calls, with either set of tools, but the run does not show how the model would do if it were allowed more.
- **One dataset accounts for three of the eight questions.** The record of "Parks Drinking Water Sources" lists eight old files before its table, and they name tables that no longer exist. In all nine attempts the baseline asked for one of these, and it never saw the ID of the right table. The live portal answers "not found" for that table too. Without this dataset the count is 15 of 15 against 10 of 15, and p = 0.06.
- **Some calls failed on their form.** In three attempts the model left out `action`, mostly by writing it inside `params`, 16 times in all, and got only the SDK's plain message about a missing field. Two of these attempts failed. Both questions still count as answered, because the other two attempts were correct.
- **The run was interrupted.** The machine ran out of memory three times during one attempt with the baseline. That attempt was started again from the beginning and the finished ones were kept. The report counts restarts only within one start of the command, so it shows none.
