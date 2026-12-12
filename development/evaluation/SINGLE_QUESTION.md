# First MedVidQA question: measured backend request

This exercise runs **only test record 0, sample_id 2711**:
“How to perform chin tucks to treat neck pain?”

The request body is only `{"query": "How to perform chin tucks to treat neck pain?"}`.
No reference video, annotated timestamps, or previous conversation is sent.

## Completed Mac run

Output: `data/performance/single-test-2711-mac-20261031/`

| Measurement | Result |
|---|---:|
| Startup, measured separately | 37.686 s |
| HTTP response time | 13.261 s |
| Backend time | 13.260 s |
| Evidence pipeline, inclusive | 5.141 s |
| Remote Voyager request, inclusive | 8.112 s |
| Outcome | answered, HTTP 200 |
| Requests submitted | 1 |
| Recorded backend spans | 87 |

Request ID: `a3d7cfa1b0e64821beda991cccb378dd`.
The backend ran on the Mac; model generation used the remote ASU RC Voyager gateway,
model `qwen35-27b`. This is the **first request after startup**, with existing disk caches
reused and zero warm-up queries. It is not a warmed steady-state benchmark.
The temporary backend was stopped after the request.

`answered` is the pipeline's outcome, not a correctness grade. It selected video
`AtKU8zw2Jxg`; the dataset reference is `h5MvX50zTLM`. Review the answer and citations
before drawing quality conclusions. Reference comparison happened after inference.

## Read the chart

Open `flame-chart.html` in a browser. Hover for exact timings; use the zoom slider.
Time goes left to right. Wider bars took longer. Lower bars are nested operations.
Do not add a parent duration to its child durations.
For example, `generation.grounding_validation` contains the model call: its 8.112 s
does **not** mean validation itself took eight seconds. Its exclusive time was 0.477 ms.
The model call occupied about 61% of this one request, including network/provider wait.
This alone does not establish a dataset-wide bottleneck.

Files in the result directory:
- `result.json`: answer, outcome, client/backend timings, attempt and request ID.
- `response.json`: complete API response, citations and abstention information.
- `request.json`: exact submitted body.
- `trace.json` / `backend.jsonl`: raw timestamped spans.
- `flame-chart.html` / `flame-chart.svg`: interactive and standalone charts.
- `trace-events.json`: trace-event export for compatible viewers.
- `protocol.json`: configuration (secrets redacted), package versions, machine,
  source/dataset hashes, cache policy, timeouts and measurement scope.
- `startup.json`: readiness timing and backend health, separate from query latency.

This measures the real `/api/query` backend, including its retrieval and generation.
It excludes frontend answer composition, authentication, browser rendering and streaming.
First-answer time and provider token usage/cost are unavailable in this run and saved
as null, not zero. A request-span flame chart does not show internal CPU stacks or
the provider's internal execution.

## Reproduce one request on the Mac (only when you want another attempt)

```bash
cd /Users/sairithwikk/Developer/Medix
uv run --env-file backend/.env --no-sync python -m development.evaluation.single_question
```

Each invocation creates a new timestamped directory. Explicit `--output` directories
must not already exist. There is no automatic retry. A 600-second client deadline is
used; a timeout/error remains in `result.json`. An interrupted or timed-out request may
have no completed backend trace; no substitute trace is fabricated. Startup failure
does not submit the question. This is a single-request diagnostic, not the resumable
full-dataset runner. Review existing outputs before intentionally running it again.

## Optional Sol reproduction — one question only

No Sol job has been submitted. The job template follows the resource and cache paths
in the existing `backend/medix_live_backend.sbatch`. Its shell syntax was checked,
but current Sol allocation access, environments, cached models and files were not
remotely verified. It requires the current backend and dataset already on Sol.
Mac and Sol timings must remain separate; compare their saved protocols first.

On your Mac, copy only the three new code files (no keys):

```bash
ssh skukunu1@sol.asu.edu 'mkdir -p "$HOME/Medix/development/evaluation"'
scp /Users/sairithwikk/Developer/Medix/development/evaluation/{single_question.py,trace_flame_chart.py,single_question.sbatch} skukunu1@sol.asu.edu:~/Medix/development/evaluation/
ssh skukunu1@sol.asu.edu
```

On Sol, inspect the paths in the template before submission. The existing private
key file is `~/Medix/backend/.env.sol.local`; do not print or paste its contents.

```bash
cd "$HOME/Medix"
sbatch --test-only development/evaluation/single_question.sbatch
# Only if the check succeeds and the configured cache paths exist:
sbatch development/evaluation/single_question.sbatch
squeue -u "$USER"
```

Replace `JOB_ID` below with the job ID returned by `sbatch`:

```bash
tail -f "medix-one-question-JOB_ID.out"
```

Results appear in `~/Medix/data/performance/single-test-2711-sol-JOB_ID/`.
The script starts and stops its own backend inside the allocation; no tunnel or
separate live server is needed. It uses CPU resources for evidence processing and
remote Voyager for generation. It will not run 20 or 3,010 questions.

For the later full evaluation, first extend and check checkpoint/resume, coverage,
retry labels and usage tracking. Do not extrapolate a full-run time/cost from this
single first-request result, and do not silently combine different configurations.
