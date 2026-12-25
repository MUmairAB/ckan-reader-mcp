# How the tools are evaluated

The question is whether a model answers questions about open data better with this server's five tools than with the portal's API offered as one tool. This page says how that is measured. **No model has been measured yet**, so there is no result to show.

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

Each question is asked three times, with seeds 1 to 3. The file gets one line per attempt: whether it was right, why it failed, and what it took. It does not hold what the model wrote. That goes to `data/transcripts/`, which is not published. An interrupted run continues when the same command is given again. `--pilot dev-01 dev-04` asks only these questions, once.

## The report

```
uv run python -m eval.harness.report eval/results/NAME-*-development.jsonl --out eval/reports/development.md
```

The report is made from these files alone and comes out the same every time. It shows the questions answered under each condition, the difference with an interval and an exact paired test, every category and every question by itself, and all settings. It refuses a run that is not complete, a pilot, a second run of the same condition, and conditions that were not run with the same settings on the same code. It can only refuse what it is given; the `run` command does not start the same run twice in one directory.
