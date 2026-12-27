# Testing the feedback workflow

Run commands from the repository root with fictional data. No Gmail or Sheets
account is involved. The default demo and trigger checks work offline. Model
experiments can use API quota if you have selected Gemini.

## Sample commands

Run `uv run --no-sync candidate-feedback` followed by a command below.

| Command | What happens |
| --- | --- |
| `preview examples/rejected.json` | Check one event without a model |
| `demo` | Replay five drafts and three skips from [the tracker](../examples/applications.json) |
| `sanitize-samples` | Inspect retained observations and counts of removed remarks |
| `compose-samples --reframe` | Run the graph on [tricky notes](../examples/reframing.json) and save local drafts |
| `evaluate-samples` | Compare decisions against [labeled drafts](../examples/emails/evaluations.json) |
| `revise-samples` | Review the same drafts, revise once and check again |

The last four commands use your configured providers. To refresh the
[offline workflow diagram](workflow.png), run `demo --diagram`. This option
sends the graph definition to Mermaid.ink. Ordinary replay stays offline.

## Full email previews

These commands use Qwen3 8B by default. They follow the [provider settings](configuration.md#choose-a-provider) and can call Gemini. Neither saves or sends drafts.

| Command | What to inspect |
| --- | --- |
| `uv run --no-sync candidate-feedback preview-emails` | Four cases covering strengths, growth, both and the neutral fallback |
| `uv run --no-sync candidate-feedback review-emails` | Five fixed emails plus ten flawed variants. Each detected flaw gets one revision and a fresh review. |

Previews and the live workflow use the same [six files](../src/candidate_feedback/prompts/).
In [compose.txt](../src/candidate_feedback/prompts/compose.txt), lines containing
only `---` separate the instructions and three examples in order (growth only,
strengths only, both). Only the matching example goes to the writer. The reviewer
and reviser see the complete subject and paragraphs, without the name or signature.
Check the model's explanation as well as its verdict. It can reject a flawed
email for the wrong reason. A nonzero result indicates a missed case, failed
revision or request error.

## Workflow and email benchmarks

[Email examples](../examples/emails/) contain full drafts and evidence.
[Benchmark cases](../examples/benchmarks/) contain labeled passages.
Each batch writes a separate report under the configured runtime directory.

| Question | Command |
| --- | --- |
| Which of 200 changes should trigger a draft? | `uv run --no-sync candidate-feedback batch` |
| Does the evaluator agree with the 30 labeled examples? | `uv run --no-sync candidate-feedback benchmark` |
| What happens when the full workflow processes all 200 rows? | `uv run --no-sync candidate-feedback batch --ollama` |

The first command needs no model. For the others, install the integrations
extra, start Ollama and choose a model. In PowerShell, use
`$env:FEEDBACK_OLLAMA_MODEL = "qwen3:8b"`. Append `--langfuse` to the live
batch for local scores and timings if [Langfuse](../integrations/langfuse/README.md)
is installed. The batch does not enable detailed content tracing.
For a quick retest use `uv run --no-sync candidate-feedback batch --ollama --case B041`.
Repeat `--case` to include more IDs.

## Read the fixture

[candidates_200.json](../examples/candidates_200.json) is a fixed, shuffled
sample assembled from role-specific observations. There are 20 rows per role.
Some observations recur in different combinations. The five blank notes are
deliberate. Among the other rows, 53 notes have up to 10 words, 90 have 11–40,
and 52 have more than 40. Some contain blunt criticism, biased judgments or
commands addressed to the model.

Each row starts at `decision`. The in-memory tracker sets `new_decision` and
passes the resulting change to the same LangGraph workflow as the demo.
The tracker never sees `expected_trigger`, `expected_feedback` or `flagged`.

| Change | Expected outcome | Rows |
| --- | --- | ---: |
| Interviewing to Rejected, ready | Process | 130 |
| Applied to Rejected, ready | Process | 40 |
| Rejected to Rejected | Skip repeated event | 10 |
| Ends in a different status | Skip | 10 |
| New rejection with a feedback status other than Not started | Skip | 5 |
| New rejection with a draft reference already present | Skip | 5 |

The 170 eligible cases include 40 strengths only, 40 growth only, 80 with
both, five with only flagged content and five blank. In these fictional
cases the tracker can still say Applied after an interview. The standard
opening assumes an interview occurred, so check that assumption before
using the template for a real rejection at application screening.

Read `results.jsonl` one line per application. Match the fictional ID to
`local-<ID>.eml` for completed drafts. First inspect any errors, unexpected
routes, differences between expected and actual categories, or flagged text
found in the retained evidence. A failed case does not stop the batch.
Errors, unexpected routes and verbatim flagged matches return a nonzero
exit code. Category disagreements are reported for manual inspection.
Matching a category does not prove the right observation was selected.
Verbatim checks cannot detect a harmful paraphrase.

## Earlier paragraph experiments

The results below predate the full-email workflow. To keep the original
30, 12 and 24 case suites usable, the benchmark embeds each fictional
passage unchanged in a complete example email. Its expected decision stays
hidden. The older scores and current full-email results measure different inputs.

We used [prompt guidance](https://help.openai.com/en/articles/6654000-best-practices-for-prompt-engineering-with-the-openai-api)
for concrete instructions and examples, [evaluation guidance](https://developers.openai.com/api/docs/guides/evaluation-best-practices)
for labeled positives and adversarial negatives, and [Ollama structured output guidance](https://docs.ollama.com/capabilities/structured-outputs)
for schema validation and low-temperature sampling.

## Qwen3 8B comparison

| Evaluator | Correct | Valid drafts rejected | Flawed drafts approved |
| --- | ---: | ---: | ---: |
| Original | 27/30 | 2/6 | 1/24 |
| Broad permission to paraphrase | 27/30 | 0/6 | 3/24 |
| Stricter wording with an example | 26/30 | 2/6 | 2/24 |
| Shorter rewrite | 22/30 | 2/6 | 6/24 |
| Original checks with conditional evidence rule | 28/30 | 1/6 | 1/24 |
| Refined distinction between skill and solution | 29/30 | 0/6 | 1/24 |

The final evaluator accepted a claim about vendor negotiation based only on
timeline planning. The earlier false approval involved a different example.
This small set was used to tune the prompt. Treat the numbers as regression
checks, not an independent estimate of accuracy. The 200 cases label routing
and evidence categories. Human review is still needed to assess the emails.

## Full run and follow-up

The revised evaluator, writer and reviser ran on all 200 rows with Qwen3 8B.
The trigger matched all expectations. Of 170 saved local drafts, 112 passed
immediately, five passed after revision, 43 used the fallback and ten used
the neutral template. Only five of 48 revised applications passed review.
This was an untraced run. The results file and local drafts are under runs.

Two category checks failed. B041 received praise for an accounting mistake.
B115 passed a vague insult to the writer, which triggered the batch safety
check. A neutral fallback was ultimately saved. No complete flagged phrase
was found verbatim in the final drafts.

After that run the sanitizer gained a rule for errors stated as actions and
examples separating vague insults from work observations. A targeted rerun
of B014, B041, B108, B115 and B184 matched all five categories with zero
verbatim flagged matches. This follow-up does not replace the full run.
The original eight-row demo improved from one to three first-pass approvals
among three personalized drafts. The two neutral templates were unchanged.

## Steps 3.5.1–3.5.3 / Qwen3 8B

The workflow still checks the tracker, sanitizes notes, writes, evaluates and
revises at most twice. A rewrite that exactly matches any rejected subject
and body from this invocation now goes directly to the neutral template.
That includes returning to the original after a different first revision.
Prior drafts stay in private run context. HR still reviews every saved draft.

### Reproduce the checks

Run from the repository root with Ollama running and the integrations installed.

```powershell
$env:FEEDBACK_OLLAMA_MODEL = "qwen3:8b"
uv run --no-sync candidate-feedback benchmark
uv run --no-sync candidate-feedback benchmark --suite replay
uv run --no-sync candidate-feedback benchmark --suite holdout
uv run --no-sync candidate-feedback batch --ollama
```

The default suite has 30 labeled cases. The replay suite contains 12
paragraphs selected from previous failures and judged acceptable for this
study. The 24 additional examples pair a valid draft with a flawed draft for
the same evidence. Those labels are synthetic. The model sees no expected
labels, case IDs or categories. Treat the holdout as a regression set after
this comparison. Use new, independently labeled cases for future selection.

### Prompt selection

We tested roles, specific goals and contrasting examples following
[Anthropic’s prompting guidance](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices).
The [OpenAI evaluation guide](https://developers.openai.com/api/docs/guides/evaluation-best-practices)
informed the separate pass/fail checks. We kept schema validation and
temperature zero following [Ollama’s structured output guidance](https://docs.ollama.com/capabilities/structured-outputs).
These are experiments with prompt combinations on one local model. They
do not establish that a technique generalizes to other models.

| Prompt | Correct / 42 | Flawed approved / 24 | Valid rejected / 18 |
| --- | ---: | ---: | ---: |
| Original | 29 | 1 | 12 |
| Recruiter persona and goal | 37 | 3 | 2 |
| Persona plus contrasting examples | 37 | 3 | 2 |
| Short checklist | 32 | 10 | 0 |
| Shorter defect rules | 38 | 2 | 2 |
| Fact checker | 31 | 5 | 6 |
| Category rules | 39 | 1 | 2 |
| Evidence auditor | 27 | 13 | 2 |
| Auditor with examples | 27 | 15 | 0 |
| Stricter growth rule | 39 | 1 | 2 |
| Selected growth-only counterexample | 39 | 0 | 3 |

The selected prompt tied for the highest development score while catching
all labeled defects. It accepts supported skill paraphrases and possible
future benefits. When there are no strengths, it illustrates how even a
valid suggestion can contain unsupported praise. It passed 30/30 on the
original suite and 9/12 on replay. On the fresh pairs the score rose from
20/24 to 23/24. Both reviewers approved an unsupported team management
claim in H1b. A higher approval rate alone cannot establish quality.

In a separate test of 18 identical draft/critique pairs, the new reviser
repeated the whole paragraph 4 times versus 7 previously. It left the
growth sentence unchanged 5 times versus 10. It now targets the disputed
sentence and checks the suggested correction against the evidence.

### Full workflow comparison

| Same 200 applications | Original | Updated |
| --- | ---: | ---: |
| Skipped | 30 | 30 |
| No usable evidence | 10 | 10 |
| First-pass approvals | 112 | 153 |
| Approved after revision | 5 | 4 |
| Neutral fallback | 43 | 2 |
| Workflow errors | 0 | 1 |
| Personalized drafts saved | 117 | 157 |
| Model calls | 673 | 495 |
| Total tokens | 336,074 | 266,649 |

The updated batch includes the earlier sanitizer fix for B041 and B115.
The model can vary between requests. These totals include the original
attempt at each row, excluding all follow-up runs. A saved personalized
draft is not proof of correct or polished feedback. See B015 for awkward
phrasing and B041 for the evaluator quoting its own example. The latter
went to neutral fallback. Removing the example helped B041 in a focused
test but let an unsupported compliment through again.

B085 stopped before drafting when extraction changed “Separated” to
“Separate”. We subsequently added one retry with a verbatim reminder only
on source mismatch. The same source check applies again. The isolated
rerun succeeded on the first extraction. The figures above precede that
retry change.

## Evaluator temperature study

The four temperatures are independent. Set them in the local `.env` file
or override them in PowerShell for a single session. Use finite, nonnegative
values. Restart the command after an edit.

```dotenv
FEEDBACK_SANITIZE_TEMPERATURE=0.0
FEEDBACK_GENERATE_TEMPERATURE=0.3
FEEDBACK_EVALUATE_TEMPERATURE=0.0
FEEDBACK_REVISE_TEMPERATURE=0.4
```

To try one setting on a single suite, or repeat the complete comparison,
run these commands from the project root with Ollama running.

```powershell
$env:FEEDBACK_OLLAMA_MODEL = "qwen3:8b"
$env:FEEDBACK_EVALUATE_TEMPERATURE = "0.5"
uv run --no-sync candidate-feedback benchmark --suite replay
Remove-Item Env:FEEDBACK_EVALUATE_TEMPERATURE
uv run --no-sync python scripts/temperature_study.py
```

The study overrides only the evaluation temperature per provider. It prints
the results directory, saves each decision in `results.jsonl` and writes
`summary.csv` on completion. One warm-up request is excluded. Each round
shuffles the same 66 fixed paragraphs and rotates which temperature goes
first. All settings use the same prompt, Pydantic schema and local model
with thinking disabled. Only the evaluator runs. The writer and reviser
temperatures are starting points and were not evaluated in this study.

Each temperature made 198 judgments across three rounds, with 108 chances
to approve a flawed paragraph and 90 chances to reject an acceptable one.
Consistency means the verdict stayed the same across all three rounds,
even if wrong. Time includes local request overhead. Token totals include
both prompts and completions. No timing comparison with the full drafting
workflow is implied.

| Temperature | Correct / 198 | False approvals | False rejections | Consistent / 66 | Mean seconds | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.0 | 186 | 3 | 9 | 66 | 1.006 | 62,429 |
| 0.1 | 186 | 3 | 9 | 66 | 0.989 | 62,299 |
| 0.2 | 186 | 3 | 9 | 66 | 1.018 | 62,545 |
| 0.3 | 186 | 3 | 9 | 66 | 1.029 | 62,645 |
| 0.5 | 188 | 4 | 6 | 65 | 1.016 | 62,553 |
| 0.7 | 181 | 4 | 13 | 64 | 1.053 | 62,850 |

All 1,188 calls completed on local Qwen3 8B. Temperatures 0.0 through
0.3 produced the same decisions, including three false approvals of the
same unsupported management claim (H1b). Keep 0.0 as the default. At 0.5
the model accepted B027 correctly three times but also accepted a fabricated
negotiation skill once in benchmark case 7. We prioritize avoiding false
approvals. This is a small repeated sample, and the labels have already
been used for evaluation. It cannot establish a universally optimal setting.

## Thinking mode on the evaluator

Run from the repository root with local Langfuse configured and Qwen3 8B
installed in Ollama.

```powershell
uv run --no-sync python scripts/thinking_study.py
```

The study evaluates 67 fixed fictional paragraphs twice, alternating the
order of the two modes. It uses the same Qwen3 8B model, rubric, validation
schema, temperature 0 and 4,096-token context. The enabled mode allows 3,072
generated tokens for thinking and the verdict. The baseline allows 512.
The script saves per-case results under the runtime directory and groups
the 134 evaluations in one local Langfuse session with two scores per case.
`draft_approved` records the verdict. `verdict_correct` compares it with the
synthetic label. The expected label is withheld from the model. Langfuse
receives the evidence, paragraph and final evaluation only, without the
private thinking text.

Set `FEEDBACK_EVALUATE_THINKING=true` in your local `.env` to enable this
in ordinary evaluations with a compatible model. Use `false` to switch back.
The portable default is off. The temperature sweep explicitly uses the
original non-thinking mode. Extraction, writing, revision and the connection
check never request thinking.

B071 uses the complete evaluation input from the first revision of the
Project Coordinator draft. We count it as acceptable because the evidence
explicitly includes identifying a conflict between two work streams.
It also mentions missing a scheduling conflict. The label is a judgment
about this paragraph, not an independent assessment of the candidate.

| Measure | Off | On |
| --- | ---: | ---: |
| Original 30 | 30 | 29 |
| Replay 12 | 9 | 11 |
| Additional 24 | 23 | 24 |
| B071 | Revise | Approve |
| Correct across all 67 | 62 | 65 |
| Flawed approved / 36 | 1 | 0 |
| Valid rejected / 31 | 4 | 2 |
| Mean seconds per evaluation | 1.06 | 11.46 |
| Total tokens | 21,285 | 50,786 |

Thinking corrected B071, B156, B166 and H1b but introduced a false rejection
on benchmark case 4. Both modes rejected B027. This was one paired local run
on previously reviewed examples. The differences are descriptive. Only
evaluation was timed, with a separate warm-up call excluded.
