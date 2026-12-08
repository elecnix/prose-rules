# Results on pull request descriptions

`prose-teacher` rewrites a pull request description until Vale passes, the facts of the draft stay in place, and a reader new to the work understands it faster. It calls models on OpenRouter through the OpenAI SDK, with zero data retention on each request.

```bash
uvx prose-teacher pr owner/repo#123 > body.md   # exit 1 when the text fails the gate
```

## The loop

1. A cheap writer, `claude-haiku-5.5`, gets a short system prompt: one line per rule in `rules.yaml`, plus the length cap. The writer reads the code through four tools that only read git objects (`read_file`, `grep`, `diff`, `list_files`). It hands in the text through a `submit` tool.

2. Checks without a model score each version:
   - Vale, with the configuration bundled in `prose_teacher/vale`
   - lost facts: each code span, path, link, reference and multi-digit number from the draft has to appear in the rewrite
   - invented names: a new code span has to exist in the code
   - the phrases that `no-self-reference` lists
   - a cap of 1.1 times the draft's length

3. A failed check goes back to the writer as feedback.

4. A readability guard, `deepseek-v4.1-flash`, compares a clean text with the draft in both orders. A text that reads worse fails.

5. When Haiku fails, `claude-sonnet-5.5` gets the case.

Vale reports its section-level checks at the start of the section with a generic message. `hints.py` repeats their measurements. The feedback then quotes the repeated opening word. For a length check, it proposes the join or split that brings the section under the threshold. A proposed join stays within the 25-word budget.

## Results

The test set holds 24 public pull requests, each with a description longer than 1,400 characters. I tuned the system on 12 of them and held the other 12 back until the end. Gemini and GPT judges, from model families other than the writers', compared each rewrite with its draft in both orders. A split verdict counts as a tie.

| Set | Gate passed | Vale findings, draft then rewrite | Cost per case | Seconds per case | Against the draft, Gemini judge | Against the draft, GPT judge |
| --- | --- | --- | --- | --- | --- | --- |
| Tuned on | 12 of 12 | 16.8 then 0 | $0.026 | 59 | 8 wins, 1 loss, 3 ties | 9 wins, 1 loss, 2 ties |
| Held out | 12 of 12 | 11.2 then 0 | $0.014 | 44 | 7 wins, 0 losses, 5 ties | 7 wins, 0 losses, 5 ties |

The losses differ. Each fell on a different case, and in each one the other judge disagreed.

### Approaches that cost more and bought nothing

- **A strong model with the whole rules file in one call.** Given `rules.yaml` and the diff, `claude-opus-5.5` and `claude-sonnet-5.5` wrote text that read better than the draft. Their output averaged 13 Vale findings, because neither model sees the linter.
- **Rounds driven by a rule judge.** With `claude-opus-5.5` as the writer, this loop cost $0.34 per case. Its rule findings matched those of the cheap writers that ran without a judge. The judges also disagree with each other: on the same drafts, Gemini counted 4.8 findings each and GPT counted 20.
- **A diff in the first prompt.** Prefilling the diff cost more than letting the writer call `diff`, and the text came out no better. Writers made one to five tool calls per case.

### Conflicts inside rules.yaml

`calibrate` runs a judge on the `bad` and `better` example of each rule. The judges flagged 93 to 99 percent of the `bad` examples under some rule.

These rules never matched under their own id, because a neighbouring rule caught the fault first: `density-beats-brevity`, `compression-keeps-the-cause`, `abstraction-level`, `native-vocabulary`, `placement` and `short-paragraphs`.

Some `better` examples break another rule. "The worker writes the row, then calls the provider" breaks `one-action-per-sentence`, and "a re-enable" breaks `real-nouns`. A text that obeys every rule as written does not exist.

`present-tense` now keeps a past event in the past tense, since both judges flagged test reports such as "CI failed once".

## Commands

| Command | Result |
| --- | --- |
| `pr owner/repo#N` | Rewrites one description and prints it |
| `golden owner/repo#N ...` | Fetches cases into `~/.cache/prose-teacher/golden` |
| `run teacher\|baseline\|original --name NAME` | Runs one system over the cases |
| `calibrate --judge MODEL` | Tests a judge on the examples in `rules.yaml` |
| `rescore RUN --judge MODEL` | Judges the texts of a run again |
| `compare RUN_A RUN_B --judge MODEL` | Compares readability pairwise |
| `report RUN ...` | Prints a Markdown table over runs |

Vale reads the bundled `prose_teacher/vale/vale.ini`, or the file `PROSE_TEACHER_VALE_CONFIG` names. Runs and cases stay under `~/.cache/prose-teacher`, outside the repository, because a case from a private repository contains private text.

## Fine-tuning a small model

A fine-tuned model would cost more to build than it saves. A case costs one to three cents, and quality comes from the gate and the hints rather than the size of the writer.

A local model makes sense for one need. Private repositories may need their text to stay on the machine. Each rewrite that passed the gate is already a training pair, from a draft and its code to the rewrite. A run over 500 public pull requests would cost about $10. A model such as `qwen3.5:2b`, trained with MLX LoRA, would then go through the same gate and the same two judges.
