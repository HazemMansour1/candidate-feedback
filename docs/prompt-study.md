# Testing the feedback workflow

Use the repository root. The input is fictional. Each run writes to a new
folder under the configured runtime directory. No Google account is involved.

## Three questions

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

## Why the prompt changed

The old rubric could ask for a growth topic when only praise was supported.
It also judged a fixed encouragement sentence that Python added back after
every revision. The evaluator now receives one evidence rule for the current
case. It and the reviser see only the editable paragraph. Python still checks
the layout, restores the encouragement and handles empty evidence.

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
