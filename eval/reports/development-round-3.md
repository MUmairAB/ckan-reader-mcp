# Evaluation on the development questions

Written by `eval/harness/report.py` from the run records. The tools, the baseline and the prompt are adjusted on these questions, so this page shows how that work stands. It is not a result.

A local model tries to answer 18 questions from a recorded copy of the City of Toronto Open Data portal: with this project's five tools, and with a baseline that offers the portal's API as one tool. Everything else is the same. It is also asked without any tools, to answer from memory. That shows whether the questions need the data. Each question is asked 3 times and counts as answered if at least 2 answers are correct. [The rubric](../questions/rubric.md) says which answers are, and what the reasons for a failure mean. The lenient score also accepts the right value anywhere in the final message.

## qwen3.5:9b

| Condition | Answered | Correct in repeat 1, 2, 3 | Answered, lenient score |
| --- | ---: | ---: | ---: |
| Designed tools | 18 of 18 | 17, 16, 18 | 18 |
| Passthrough baseline | 10 of 18 | 12, 11, 9 | 11 |
| No tools | 0 of 18 | 0, 1, 0 | 1 |

With the designed tools, qwen3.5:9b answered 18 of 18 development questions; with the passthrough baseline, 10 of 18. The designed tools did better.

The difference is +8 questions, with a 95% interval from +4 to +12 (paired bootstrap over questions, 10,000 resamples). 8 questions were answered only with the designed tools and 0 only with the baseline; the exact paired test gives p = 0.008.

That counts every question by itself, but questions about one dataset can succeed or fail together. With the 6 datasets as the units, the interval is from +6 to +12, and an exact sign-flip test gives p = 0.031. Only if both p-values are below 0.05 and both intervals leave out 0 is a difference reported here without the remark that it can be chance.

| Category | Questions | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: | ---: |
| `catalogue_lookup` | 3 | 3 | 3 | 0 |
| `row_lookup` | 3 | 3 | 2 | 0 |
| `filtered_count` | 3 | 3 | 3 | 0 |
| `extreme` | 3 | 3 | 2 | 0 |
| `aggregate` | 3 | 3 | 0 | 0 |
| `two_step` | 3 | 3 | 0 | 0 |

| Why an attempt failed | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: |
| `malformed_tool_call` | 0 | 6 | 0 |
| `answered_without_looking` | 0 | 0 | 50 |
| `context_overflow` | 0 | 0 | 0 |
| `step_limit` | 2 | 13 | 0 |
| `gave_up` | 0 | 0 | 3 |
| `wrong_source` | 0 | 0 | 0 |
| `bad_arguments` | 0 | 0 | 0 |
| `wrong_answer` | 1 | 3 | 0 |
| All failed attempts | 3 of 54 | 22 of 54 | 53 of 54 |

| Mean per attempt | Tool calls | Failed calls | Characters returned by tools | Prompt tokens | Reply tokens | Seconds (median) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Designed tools | 4.3 | 0.1 | 5,651 | 15,746 | 476 | 19 |
| Passthrough baseline | 5.1 | 0.7 | 11,721 | 28,492 (of 48 attempts) | 637 (of 48 attempts) | 35 |
| No tools | 0.0 | 0.0 | 0 | 158 | 426 | 7 |

Prompt tokens are added up over all replies of an attempt. The model reads the whole conversation again for each reply, so a longer attempt counts its beginning several times. Ollama does not say how many tokens the tools' results alone have.

### Each question

| Question | Category | Designed tools | Passthrough baseline | No tools |
| --- | ---: | ---: | ---: | ---: |
| dev-01 | `row_lookup` | 2 of 3 | 3 of 3 | 0 of 3 |
| dev-02 | `extreme` | 2 of 3 | 3 of 3 | 0 of 3 |
| dev-03 | `two_step` | 3 of 3 | 1 of 3 | 0 of 3 |
| dev-04 | `row_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-05 | `extreme` | 3 of 3 | 2 of 3 | 0 of 3 |
| dev-06 | `two_step` | 3 of 3 | 0 of 3 | 0 of 3 |
| dev-07 | `row_lookup` | 3 of 3 | 1 of 3 | 0 of 3 |
| dev-08 | `extreme` | 3 of 3 | 1 of 3 | 0 of 3 |
| dev-09 | `two_step` | 2 of 3 | 0 of 3 | 1 of 3 |
| dev-10 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-11 | `filtered_count` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-12 | `aggregate` | 3 of 3 | 1 of 3 | 0 of 3 |
| dev-13 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-14 | `filtered_count` | 3 of 3 | 2 of 3 | 0 of 3 |
| dev-15 | `aggregate` | 3 of 3 | 0 of 3 | 0 of 3 |
| dev-16 | `catalogue_lookup` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-17 | `filtered_count` | 3 of 3 | 3 of 3 | 0 of 3 |
| dev-18 | `aggregate` | 3 of 3 | 0 of 3 | 0 of 3 |

### Settings

| Setting | Value |
| --- | --- |
| Model | `qwen3.5:9b`, 9.7B, nvfp4 |
| Digest | `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911` |
| Format and engine | safetensors, mlx |
| Ollama | 0.40.26 |
| Sampling, as the model is shipped | repeat_penalty 1, temperature 1, top_k 20, top_p 0.95, draft_num_predict 3, min_p 0, presence_penalty 1.5 |
| Thinking | off |
| Context | 16,384 tokens |
| Longest reply | 4,096 tokens |
| Tool calls allowed | 8 |
| Characters shown of a result | 4,000 |
| Seeds | 1 to 3 |
| Machine | Apple M3 Pro, 18 GiB memory, macOS 26.7.3 |
| Finished | 2026-12-29 to 2026-12-29 |
| Attempts started more than once, as far as recorded | Designed tools 0; Passthrough baseline 0; No tools 0 |
| Code | `28d9ad31234a2e28c9a0d393473838e32f04da54` |

## What to keep in mind

- A language model proposed the questions and their reference answers, and a script recomputes every answer from the recorded data. A person had reviewed 0 of the 18 when they were run.
- Aggregate questions favour the designed tools by construction. They are one category in six.
- The recorded portal ranks search results by simple rules of its own, so their order can differ from the live portal's. That holds for both sets of tools.
- The datasets are a second random draw. The rubric says why the first was discarded.
- Times depend on the machine and on what else it was doing.

## Withdrawn questions

None.

## What was run

| File | SHA-256 |
| --- | --- |
| Questions | `32164c538a883a236eae44a7149b4021965a3698aef8cc982c1e6b6dc9a43a38` |
| Snapshot manifest | `d15d823aaf759fe9e4fbb38e94d8b79f23ad8c912f9a15bc7f602a2a964c3061` |
| System prompt with either set of tools | `a078a4d9032b4c958b45333ed188cb22bbb4bfb6414134007d15d2b6d366a85d` |
| System prompt without tools | `8aa55cc7c17343626a54bf6fde7a036b5f92436e76eee864016d602c166c4e1d` |
| Tool listing, Designed tools | `da34e9131a725fd8ac25a87018483adfeb33e578a4e6cca40fa1aa37dd562ae4` |
| Tool listing, Passthrough baseline | `735b1cc373b9d5f7ff1274770bcb4093808d7ba838ab8c6db48e18990dbb71ba` |
