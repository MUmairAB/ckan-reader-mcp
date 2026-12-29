# How the tools are evaluated

The question is whether a model answers questions about open data better with this server's five tools than with the portal's API offered as one tool. This page says how that was measured, and what came out for one model.

With the designed tools, qwen3.5:9b answered 31 of 36 held-out questions; with the passthrough baseline, 17 of 36. The designed tools did better. These are the held-out questions, asked once with a setup that had been [frozen](#what-was-frozen) before. [The result](#the-result) says how sure this is and what it does not show.

## What is compared

| Condition | What a model gets |
|---|---|
| `designed` | the five tools of this server |
| `passthrough` | one tool, `ckan_api(action, params)`, which returns the portal's raw JSON |
| `no_tools` | the question alone, to see whether it can be answered from memory |

Everything else is the same for the two sets of tools: the model and its settings, the system prompt, at most 8 tool calls, at most 4,000 characters shown of a result, and the [recorded copy](frozen-portal.md) of Toronto's portal behind both sets of tools. The description of `ckan_api` is written with the same care as those of the five tools: it shows a whole call for each step of the usual way and names the traps of the API. A call with `action` or a parameter in the wrong place is carried out if it can be read in one way only.

Without tools the model gets another prompt, which says that nothing can be looked up and asks for its best guess. In a first try it got the same prompt as with tools, which speaks of tool calls. In five of six attempts it wrote down calls that nobody would run, and gave no answer.

## Questions and scoring

There are 72 questions about 24 datasets, drawn at random: 18 to develop the tools with, 36 held out for the reported result, and 18 in reserve. They were written before the tools. [The rubric](../eval/questions/rubric.md) says what makes a question valid, which answers are accepted, and how a failed attempt is labelled. Code decides all of it, and no model takes part in scoring.

The questions were proposed by a language model, and a script recomputes every answer from the recorded data. No person has reviewed them. A language model did it instead, in two runs that took no part in making the tools. It worked out every answer from the recorded data before it looked at the proposed one. It found no wrong answer and asked for changes to seven questions, four held out and three in reserve: a clearer wording for three, more accepted spellings for four. They were made before any held-out question was run. That finds wrong answers and second readings, but this reviewer can share the blind spots of the model that proposed the questions. The held-out questions cannot be run without a review: the run checks for each question that its exact wording and answer were accepted, and the report says by whom.

The questions and the tools were made in the same project, so the held-out questions were not unknown when the tools were designed. Since the first development run, changes to the tools and to the baseline rest on the development questions and on a review of the code, never on the held-out questions.

## What the tools allow

A scripted caller makes the calls a careful person would make for one question. It goes through the same loop as a model, with the same limits. The number of questions answered this way says what a set of tools allows, not what a model manages with it.

| Questions | Designed tools | Passthrough baseline |
|---|---:|---:|
| Development | 18 of 18 | 18 of 18 |
| Held out | 35 of 36 | 36 of 36 |

So with one exception a model that fails does not fail because the answer is out of reach. The exception is held-31: its answer stands in a part of a long text that the designed tools cut off, and none of them shows the rest. No script needs more than 6 of the 8 calls. Those for the held-out questions were written after the held-out run, by a language model that took no part in the tuning and did not look at how the model had done.

```
uv run python -m eval.harness.scripted --condition designed --split held_out --snapshot eval/snapshot/toronto --out eval/results/designed-ceiling-held-out.json
```

The same callers check an installed server. This starts it as a client does, and fails if it lists other tools than the measured ones, or if any result differs from what the code in this repository gives:

```
uv run python -m scripts.check_installed uvx --from git+https://github.com/MUmairAB/ckan-reader-mcp ckan-reader-mcp
```

## Running a model

The model runs in [Ollama](https://ollama.com) on the same machine and must be installed already; the command downloads nothing and refuses models that run in Ollama's cloud. It has been used with Ollama 0.40.25 and 0.40.26.

```
uv run python -m eval.harness.run --model NAME --condition designed --snapshot eval/snapshot/toronto --out eval/results/NAME-designed-development.jsonl
```

Each question is asked three times, with seeds 1 to 3. The file gets one line per attempt: whether it was right, why it failed, and what it took. It does not hold what the model wrote. That goes to `data/transcripts/`, which is not published. An interrupted run continues when the same command is given again. The attempt it was in is made again, and its record says how often it was started. A seed does not bring a reply back: four attempts repeated with the same seed all went differently, so the three repeats are three samples. `--pilot dev-01 dev-04` asks only these questions, once. `--calls 12` allows 12 tool calls instead of 8; the file records the limit, and the report refuses conditions that were run with different ones.

## The report

```
uv run python -m eval.harness.report eval/results/NAME-*-development.jsonl --out eval/reports/development.md
```

The report is made from these files and comes out the same every time. It shows the questions answered under each condition, the difference with an interval and an exact paired test, every category and every question by itself, and all settings.

Three questions share each dataset and can succeed or fail together, so the report works out the interval and a test a second time with the dataset as the unit. It says that one side did better, without adding that this can be chance, only if both intervals leave out 0 and both p-values are below 0.05. This rule was set after the development runs and before any held-out question was run. It refuses a run that is not complete, a pilot, a second run of the same condition, and conditions that were not run with the same settings on the same code. It can only refuse what it is given; the `run` command does not start the same run twice in one directory.

## The result

`qwen3.5:9b` was asked the 36 held-out questions on 29 December 2026, three times under each condition. [The report](../eval/reports/held-out.md) has every question, category and setting.

| Condition | Answered | Correct in repeat 1, 2, 3 | Answered, lenient score |
| --- | ---: | ---: | ---: |
| Designed tools | 31 of 36 | 32, 31, 32 | 33 |
| Passthrough baseline | 17 of 36 | 16, 18, 21 | 19 |
| No tools | 1 of 36 | 0, 1, 1 | 3 |

The difference is 14 questions, with a 95% interval from 6 to 21 (p = 0.003 in the exact paired test). With the 12 datasets as the units it is from 7 to 20 (p = 0.008); the last digit of an interval can differ by one with other random draws. So by the rule above the designed tools did better, and chance is an unlikely reason.

Where the difference comes from:

- **Most failed attempts of the baseline ended at the limit of 8 calls:** 35 of 53, against 7 of 13 with the designed tools. All 36 questions can be answered with it, in at most 6 calls each (see [above](#what-the-tools-allow)), so it is how the calls were used that counts. 94 of its calls failed: 49 asked for something the portal does not have, 31 were queries it refused, 13 had a fault in their form (see below), and 1 named an action that does not exist. More calls alone may not help: in the [development run with 12](#development-runs) the baseline did not answer more questions. An attempt with the baseline took 5.6 calls on average, of which 0.9 failed, and the tools returned 12,493 characters. With the designed tools it was 4.5 calls, of which 3 failed in all 108 attempts together, and 6,292 characters.
- **Counting, calculating and finding a row gained most.** The designed tools answered all 18 of these questions and the baseline 6. In the other three kinds the two were within one question of each other: 5 and 5 in looking up a dataset, 5 and 4 in finding the highest or lowest value, 3 and 2 with two steps.

What it does not show:

- **The designed tools are not better at everything.** They answered only 3 of the 6 questions that take two steps. Three questions were answered only with the baseline, and with the designed tools none of the nine attempts at these was correct. One of the three, held-31, cannot be answered with them at all, because they cut off the text that holds the answer. The portal's raw answer shows it. The lenient score counts it for them all the same, because an accepted spelling happens to stand in two of the messages; without it that score is 32.
- **It is one small model on one machine, with one recorded portal.** Another model can gain more or less. A larger one may need the designed tools less.
- **No person has reviewed the questions or their answers.** Language models proposed and reviewed them, in the same project that made the tools.
- **Questions that ask for a calculation favour the designed tools by construction,** because one of the five tools calculates over a whole table and the baseline has no action that does. Without them the count is 25 of 30 against 15, with an interval from 3 to 17 (p = 0.02, and 0.03 with the datasets as the units). This was worked out after the run.
- **The baseline's answers were often cut.** The limit of 4,000 characters cut 226 of its 507 results that were not errors, in 105 of its 108 attempts. It cut none of the 485 of the designed tools, which keep to it by returning less and saying so. A cut result does not decide an attempt: 54 of the 55 correct ones had at least one. No larger limit was tried, so the baseline may do better with one.
- **Faults in the form of calls, and a stop, may have cost the baseline up to four questions.** Two of its attempts ended in a call that Ollama could not read. In seven others 13 calls were refused because `params` was not valid JSON, with a quotation mark missing or too many. The refusal does not name that fault, and one attempt lost 6 of its 8 calls this way; 15 calls in four of the development runs were refused for the same reason. One more attempt was cut off by the stop described next, and failed when it was made again. All of these count as they ended. Had every one been correct, the baseline would have answered 21 questions, and the difference would be 10. By the rule the designed tools would still have done better, with intervals from 3 to 17, but with the datasets as the units only just (p = 0.02, and 0.047 by dataset).
- **The run was not made in one go.** It was stopped by hand after an hour, with the designed tools finished and 44 of 108 attempts of the baseline made, and went on eleven hours later with the same setup.

## Development runs

`qwen3.5:9b` (Ollama's MLX build with `nvfp4` weights, thinking off) was asked all 18 development questions three times with each set of tools. A question counts as answered if at least two of the three answers are correct. After a run the failed attempts are read, and both sets of tools may be changed before the next one. There were three such rounds; in the first, only the baseline was changed. The third also asked the questions without tools. The run with 12 calls was not one of them: it checked a setting. Dates are in UTC, as in the reports.

Thinking was switched off after a pilot, in which six of the questions were asked once with each setting. With thinking on, the designed tools gave 6 correct answers of 6 and the baseline 3; with it off, 6 and 2. The rule was to take the faster setting if the two were at most one answer apart.

| Run | Changed before it | Designed tools | Passthrough baseline |
|---|---|---:|---:|
| [First run](../eval/reports/development.md), 26 December 2026 | | 18 of 18 | 10 of 18 |
| [Round 1](../eval/reports/development-round-1.md), 26 and 27 December 2026 | Baseline: an example of a whole call, and refusals that say what to correct. Designed tools: nothing. | 17 of 18 | 9 of 18 |
| [Round 2](../eval/reports/development-round-2.md), 27 December 2026 | Baseline: the usual steps shown as whole calls, "Page not found" explained, and a call with misplaced arguments carried out. Designed tools: search results give the ID of a dataset's only table, and a search for rows that finds none says what else to try. | 17 of 18 | 11 of 18 |
| [With 12 calls](../eval/reports/development-12-calls.md), 27 December 2026 | Allowed: 12 tool calls instead of 8. Baseline: a fault corrected. Designed tools: the table's ID taken out of search results again. | 18 of 18 | 11 of 18 |
| [Round 3](../eval/reports/development-round-3.md), 29 December 2026 | Baseline: its description corrected and completed (see below), and advice that fits the action when an answer was cut. Designed tools: the advice on how to write a day comes only after a search for one. | 18 of 18 | 10 of 18 |

The difference was 8 questions in the first two runs, with a 95% interval from 4 to 12 and p = 0.008 in the exact paired test. It was 6 in round 2, from 2 to 10, p = 0.03, and 7 with 12 calls, from 3 to 11, p = 0.02. In round 3 it was 8 again, from 4 to 12, p = 0.008. Of the 54 attempts, 54, 51, 48, 52 and 51 were correct with the designed tools, and 28, 26, 33, 32 and 32 with the baseline.

Three questions share each dataset. With the six datasets as the units instead of the questions, the intervals are from 4 to 13, 4 to 11, 3 to 9, 3 to 12 and 6 to 12. In the first four runs p is 0.06, because in one of the six datasets there was no difference; so each of those differences can be chance. In round 3 the designed tools answered more questions in all six, which gives p = 0.03, the lowest value that six datasets allow.

Without tools the model answered none of the 18 questions. One of its 54 attempts was correct, a guess at a small number. So this model cannot answer these questions from memory.

Between the first two runs the designed tools were the same and still lost three attempts. Ollama had been updated in between, but the try of round 1 that was set aside (see below) ran on the old version and had 49 of 54 as well. So differences of this size appear without any change to the tools.

What the runs decided:

- **The baseline keeps its new description.** Before round 2 was run, the rule was set that it would go back to the old one with fewer than 9 questions answered. It answered 11.
- **The table's ID in search results was taken out again.** It was to stay only if the designed tools answered at least 17 questions with at most 209 calls, a tenth fewer than in round 1. They needed 224, because in 25 of the 35 attempts where the first match had only one table the model read the dataset's record all the same.
- **A fault in the baseline was found and corrected.** When the model wrote a whole call inside `params`, the inner `params` went to the portal as if it were a parameter. One attempt lost all eight calls that way. It did not decide its question, which was answered in the other two.
- **The limit stays at 8 calls.** Before the run with 12 calls, which used the baseline's earlier description, the rule was set that the held-out questions would get 12 if the baseline then answered more than the 11 questions of round 2. It answered 11 again. One more correct attempt would have made it 12, but the number of correct attempts did not rise either, and of the 14 attempts that used more than 8 calls only one was correct.
- **Nothing was changed after round 3.** Before it was run, the rule was set that the corrected description stays whatever the score, and that only a fault would lead to another change. The six attempts that ended in a call Ollama could not read were examined as a possible fault. None was found in the harness or in the way Ollama reads calls; the rest is not settled (see below).

`gemma4:12b` was tried on six of the questions, once with each setting. The designed tools gave 4 correct answers of 6 with thinking on and with it off, and the baseline, still with its earlier description, 2 and 2. Five of these 24 attempts ended because Ollama could not read the call that the model wrote. The model was asked 30 more times at those five places, and its raw text was kept: Ollama refused 20 calls. In 17 of them the call was clear, but a filter named a column with a space, `Decision Body`, which Ollama cannot read in the form this model writes; the other three were written wrongly. So with this version of Ollama, runs of `gemma4:12b` would measure its reading of calls as well.

These runs show how the work went and are not the result of the evaluation. No person has reviewed the questions, and it is one model on one machine. Nine more things limit what it says:

- **Until round 3 the baseline was told less than it should have been.** After the first four runs a review of the code found that the description of `ckan_api` was wrong about one kind of search: it did not say that the portal ignores common words such as "no" or "other". It also did not name the setting `language: "simple"`, without which a search in whole rows misses about a third of the words, although the five tools send it with every search. And it did not say that numbers in a text column sort as text, or that the total is lost when an answer is cut. The description was corrected before round 3, and each of its statements about searching, sorting and counting is tested against the recorded portal. The baseline did not answer more questions with it. The model set `language: "simple"` in only 1 of its 10 searches for words in rows.
- **Some calls of the baseline could not be read at all.** Ollama refused a call, which ends the attempt, once in round 1, three times with 12 calls and six times in round 3, and never in the 270 attempts with the designed tools. Such attempts count as failed. A host that repairs these calls could give the baseline more: had all six attempts of round 3 been correct, it would have answered 13 questions and not 10, and the difference could be chance (p = 0.06).

  Ollama's reading of calls is not the cause. The model was asked 75 more times at the places of three of the refused calls of round 3, and its raw text was kept. All 14 calls that Ollama refused were malformed, nearly always because the tag that ends the parameter `action` was missing, and all 60 well-formed ones were read.

  Whether the model leaves the tag out or the engine that Ollama runs it with is not known. All six places were also tried 90 times in two ways with the same seeds. The calls were unreadable in 15 replies asked for as in a run, and malformed in 7 asked for as plain text; 9 pairs failed only in the first way and 1 only in the second (p = 0.02). This difference is not explained. The engine guesses up to three tokens ahead to be faster, which could be a cause. Asking for this to be turned off, 80 times at four of the places, gave 21 unreadable replies against 14 without that request, but the replies came no slower, so it probably had no effect and the test decides nothing.
- **The designed tools are at or near the ceiling.** These questions can hardly show whether a change makes the tools better, nor how large the difference is on harder questions. The pilot had already given 6 of 6 with the designed tools, although it was meant to show that neither set of tools answers all six. The full run was made all the same, because the baseline had room and twelve questions had not been tried.
- **The search for rows finds whole words only.** One question is about a fountain that is "leaking". Up to round 2 the model found it whenever it searched for that word, and got stuck when it searched for "leak"; the note added in round 2 did not change that. In the run with 12 calls it began with "leak" each time and found the fountain all the same, twice within 8 calls. The designed tools answered this question in 3, 1, 0, 3 and 2 of 3 attempts, and the baseline never.
- **The baseline mostly ran out of calls.** That ended 22 of its 26 failed attempts in the first run, 18 of 28 in round 1, 17 of 21 in round 2, 13 of 22 in round 3, and still 11 of 22 when 12 calls were allowed. The scripted caller needs at most 5, with either set of tools. No higher limit was tried: one attempt had filled the model's context of 16,384 tokens after 11 calls, and another came close to that.
- **The limit of 4,000 characters cuts the results of the baseline only.** The five tools keep to it by returning fewer rows and saying so. The portal's raw JSON is cut where the limit falls, with a note that tells how long the whole answer is. In the five runs this happened to 89 of 211, 92 of 212, 97 of 218, 106 of 246 and 98 of 240 results of the baseline that were not errors. A cut result does not decide an attempt: 148 of the 151 correct attempts had at least one, and so did 112 of the 119 that failed. In five of the six datasets the raw record names the right table within the first 4,000 characters. In the sixth, the one described next, it does so only after 9,900. No larger limit was tried, so the baseline may do better with one.
- **One dataset has a trap for the baseline.** The record of "Parks Drinking Water Sources" lists eight old files before its table, and they name tables that no longer exist. The live portal answered "not found" as well for the one that was tried there. In the first two runs the baseline asked for one of these in all nine attempts and never saw the ID of the right table. In round 2, and again with 12 calls, it got to the right table in three of nine, and in round 3 in seven of nine, two of them correct. Without the three questions about this dataset the count is 15 of 15 against 10, 9, 11, 11 and 10 of 15 (p = 0.06, 0.03, 0.13, 0.13 and 0.06).
- **Some calls failed on their form.** In the first run `action` was missing or misplaced in three attempts, and the model got only the SDK's plain message about a missing field; two of them failed. In round 1 the model wrote `action` inside `params` in two attempts, 15 times in all, and was told each time where it belongs. It never corrected itself, and both failed. Such calls are carried out since round 2.
- **Three of the runs were interrupted.** In the first run the machine ran out of memory three times during one attempt with the baseline, which was made again. A first try of round 1 ended after 97 of 108 attempts, when the machine crashed and came back with a newer Ollama. The round was run again from the beginning, and only the new run counts; the 97 attempts had 49 of 54 correct with the designed tools and 24 of 43 with the baseline. The new run was stopped five times to leave memory to other programs, during two attempts with the designed tools, which were then made again. Long attempts are stopped more often and also fail more often, so up to two of the 51 correct attempts may be owed to this. No question's result is, because the other two attempts at it were correct. The run with 12 calls was stopped four times when memory ran low, each time during an attempt with the baseline. Two of the four were correct when made again, and one of them decided its question, so the baseline's 11 may owe one question to this. The records of these runs count only starts within one command, so the reports show none of this; later records count every start. Round 3 ran without an interruption.

## What was frozen

The held-out questions were run with exactly this, once for each condition:

```
uv run python -m scripts.held_out_run designed
```

This command takes no option but the condition and does not start a finished run again. It compares the installed model, the version of Ollama, every setting, the prompts, the tools and the recorded portal with round 3, and the code with this table, and starts only if all are the same; `--check` only compares. A test also fails when the code, the prompts, the tools or a default setting no longer agree with the table.

The question files are not part of it, because the review could still correct them. It corrected no development question. The records of the held-out run name a later commit than the table, `280f3b4`, the one that holds the reviewed questions.

Between round 3 and the held-out run the code that a run uses changed in one respect, in `e60a191`: it tells a review by a model from one by a person, and accepts either. The table gives the hash of the code before and after that change. The prompts, the tools, the settings and the scoring are those of round 3.

Since the held-out run nothing that a run loads has changed. Two other files have: the command line, so that Ctrl-C ends the server over HTTP while a client is connected, and the script that writes the notice of the recorded copy. The third hash covers only what a run loads. It was the same at `280f3b4`, and a test compares it with today's code.

| What | Frozen value |
|---|---|
| Commit | `28d9ad31234a2e28c9a0d393473838e32f04da54` |
| Code at that commit | `31f7285671b93662d21da512544fa70e8d156fa2a6921f359f7ca70ac8650ba9` |
| Code | `dfe4502f9dcb5cb763e198d99fe6c4d8fa45d81c76a8b39e6a63332cfdf4ce4c` |
| Code that a run loads | `c74ff4d96355584ccf84d1121844a4c6af3b01e90b67641f6cd36c6744418749` |
| Tool listing, designed tools | `da34e9131a725fd8ac25a87018483adfeb33e578a4e6cca40fa1aa37dd562ae4` |
| Tool listing, passthrough baseline | `735b1cc373b9d5f7ff1274770bcb4093808d7ba838ab8c6db48e18990dbb71ba` |
| System prompt with either set of tools | `a078a4d9032b4c958b45333ed188cb22bbb4bfb6414134007d15d2b6d366a85d` |
| System prompt without tools | `8aa55cc7c17343626a54bf6fde7a036b5f92436e76eee864016d602c166c4e1d` |
| Recorded portal | manifest `d15d823aaf759fe9e4fbb38e94d8b79f23ad8c912f9a15bc7f602a2a964c3061` |
| Model | `qwen3.5:9b`, digest `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911`, thinking off |
| Ollama | 0.40.26 |
| Tool calls allowed | 8 |
| Characters shown of a result | 4,000 |
| Context | 16,384 tokens |
| Longest reply | 4,096 tokens |
| Repeats | 3, with seeds 1 to 3 |

All hashes are SHA-256. The first two named "Code" cover `src`, `uv.lock` and most of `eval/harness`; `scripts/held_out_run.py` makes the third and lists what it leaves out. The rule for calling one side better is in [The report](#the-report) and is frozen as well.
