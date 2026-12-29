# Evaluation on the held-out questions

Written by `eval/harness/report.py` from the run records. The tools, the baseline and the prompt were not adjusted on these questions. The questions and the tools have the same author.

A local model tries to answer 36 questions from a recorded copy of the City of Toronto Open Data portal: with this project's five tools, and with a baseline that offers the portal's API as one tool. Everything else is the same. It is also asked without any tools, to answer from memory. That shows whether the questions need the data. Each question is asked 3 times and counts as answered if at least 2 answers are correct. [The rubric](../questions/rubric.md) says which answers are, and what the reasons for a failure mean. The lenient score also accepts the right value anywhere in the final message.

## qwen3.5:9b

| Condition | Answered | Correct in repeat 1, 2, 3 | Answered, lenient score |
| --- | ---: | ---: | ---: |
| Designed tools | 31 of 36 | 32, 31, 32 | 33 |
| Passthrough baseline | 17 of 36 | 16, 18, 21 | 19 |
| No tools | 1 of 36 | 0, 1, 1 | 3 |

With the designed tools, qwen3.5:9b answered 31 of 36 held-out questions; with the passthrough baseline, 17 of 36. The designed tools did better.

The difference is +14 questions, with a 95% interval from +6 to +21 (paired bootstrap over questions, 10,000 resamples). 17 questions were answered only with the designed tools and 3 only with the baseline; the exact paired test gives p = 0.003.

That counts every question by itself, but questions about one dataset can succeed or fail together. With the 12 datasets as the units, the interval is from +7 to +20, and an exact sign-flip test gives p = 0.008. Only if both p-values are below 0.05 and both intervals leave out 0 is a difference reported here without the remark that it can be chance.

| Category | Questions | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: | ---: |
| `catalogue_lookup` | 6 | 5 | 5 | 1 |
| `row_lookup` | 6 | 6 | 2 | 0 |
| `filtered_count` | 6 | 6 | 2 | 0 |
| `extreme` | 6 | 5 | 4 | 0 |
| `aggregate` | 6 | 6 | 2 | 0 |
| `two_step` | 6 | 3 | 2 | 0 |

| Why an attempt failed | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: |
| `malformed_tool_call` | 0 | 2 | 0 |
| `answered_without_looking` | 0 | 0 | 98 |
| `context_overflow` | 0 | 1 | 2 |
| `step_limit` | 7 | 35 | 0 |
| `gave_up` | 0 | 0 | 6 |
| `wrong_source` | 0 | 0 | 0 |
| `bad_arguments` | 0 | 0 | 0 |
| `wrong_answer` | 6 | 15 | 0 |
| All failed attempts | 13 of 108 | 53 of 108 | 106 of 108 |

| Mean per attempt | Tool calls | Failed calls | Characters returned by tools | Prompt tokens | Reply tokens | Seconds (median) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Designed tools | 4.5 | 0.0 | 6,292 | 17,268 | 483 | 19 |
| Passthrough baseline | 5.6 | 0.9 | 12,493 | 29,912 (of 106 attempts) | 665 (of 106 attempts) | 35 |
| No tools | 0.0 | 0.0 | 0 | 155 | 735 | 10 |

Prompt tokens are added up over all replies of an attempt. The model reads the whole conversation again for each reply, so a longer attempt counts its beginning several times. Ollama does not say how many tokens the tools' results alone have.

### Each question

| Question | Category | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: | ---: |
| held-01 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-02 | `filtered_count` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-03 | `aggregate` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-04 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-05 | `filtered_count` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-06 | `aggregate` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-07 | `row_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-08 | `extreme` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-09 | `two_step` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-10 | `row_lookup` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-11 | `extreme` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-12 | `two_step` | 1 of 3 | 1 of 3 | 0 of 3 |
| held-13 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 2 of 3 |
| held-14 | `filtered_count` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-15 | `aggregate` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-16 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-17 | `filtered_count` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-18 | `aggregate` | 3 of 3 | 2 of 3 | 0 of 3 |
| held-19 | `row_lookup` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-20 | `extreme` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-21 | `two_step` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-22 | `row_lookup` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-23 | `extreme` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-24 | `two_step` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-25 | `catalogue_lookup` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-26 | `filtered_count` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-27 | `aggregate` | 3 of 3 | 2 of 3 | 0 of 3 |
| held-28 | `row_lookup` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-29 | `extreme` | 0 of 3 | 2 of 3 | 0 of 3 |
| held-30 | `two_step` | 1 of 3 | 0 of 3 | 0 of 3 |
| held-31 | `catalogue_lookup` | 0 of 3 | 3 of 3 | 0 of 3 |
| held-32 | `filtered_count` | 3 of 3 | 1 of 3 | 0 of 3 |
| held-33 | `aggregate` | 3 of 3 | 0 of 3 | 0 of 3 |
| held-34 | `row_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-35 | `extreme` | 3 of 3 | 3 of 3 | 0 of 3 |
| held-36 | `two_step` | 0 of 3 | 2 of 3 | 0 of 3 |

### Settings

| Setting | Value |
| --- | --- |
| Model | `qwen3.5:9b`, 9.7B, nvfp4 |
| Digest | `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911` |
| Format and engine | safetensors, mlx |
| Ollama | 0.40.26 |
| Sampling, as the model is shipped | top_p 0.95, draft_num_predict 3, min_p 0, presence_penalty 1.5, repeat_penalty 1, temperature 1, top_k 20 |
| Thinking | off |
| Context | 16,384 tokens |
| Longest reply | 4,096 tokens |
| Tool calls allowed | 8 |
| Characters shown of a result | 4,000 |
| Seeds | 1 to 3 |
| Machine | Apple M3 Pro, 18 GiB memory, macOS 26.7.3 |
| Finished | 2026-12-29 to 2026-12-29 |
| Attempts started more than once, as far as recorded | Designed tools 0; Passthrough baseline 1, of which 0 correct; No tools 0 |
| Code | `280f3b487d96796309af4ca55f6ccdc8fb2d87fa` |

## What to keep in mind

- A language model proposed the questions and their reference answers, and a script recomputes every answer from the recorded data. A person had reviewed 0 of the 36 when they were run. A language model that took no part in the tuning had reviewed 36; it can have the same blind spots as the one that proposed them.
- Aggregate questions favour the designed tools by construction. They are one category in six.
- The recorded portal ranks search results by simple rules of its own, so their order can differ from the live portal's. That holds for both sets of tools.
- The datasets are a second random draw. The rubric says why the first was discarded.
- Times depend on the machine and on what else it was doing.

## Withdrawn questions

None.

## What was run

| File | SHA-256 |
| --- | --- |
| Questions | `1c7f9df4587771d9c2faa51ac7dd9bef0e46c9647c66c8d517b480e0433439cf` |
| Snapshot manifest | `d15d823aaf759fe9e4fbb38e94d8b79f23ad8c912f9a15bc7f602a2a964c3061` |
| System prompt with either set of tools | `a078a4d9032b4c958b45333ed188cb22bbb4bfb6414134007d15d2b6d366a85d` |
| System prompt without tools | `8aa55cc7c17343626a54bf6fde7a036b5f92436e76eee864016d602c166c4e1d` |
| Tool listing, Designed tools | `da34e9131a725fd8ac25a87018483adfeb33e578a4e6cca40fa1aa37dd562ae4` |
| Tool listing, Passthrough baseline | `735b1cc373b9d5f7ff1274770bcb4093808d7ba838ab8c6db48e18990dbb71ba` |
