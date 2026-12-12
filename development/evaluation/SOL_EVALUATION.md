# Backend evaluation: pilot then full run

The new files prepare jobs; no Sol job has been submitted. Local validation covers Python syntax, 20/3010 dataset counts, shell syntax and synthetic summary statistics. The batch runner has not yet completed a live Sol integration run. The pilot is the integration gate before the full evaluation.

## What is measured

One stateless backend HTTP request per question, concurrency one. Only `query` is submitted. Startup is recorded separately in sessions.jsonl. No warm-up question is issued; each backend process's first request is labelled separately. Existing disk caches remain available and later requests reuse process caches. This is not a cold-cache experiment. Remote Voyager generation is included, but Next.js and browser time are excluded.

The 20-question manifest is the first 14 train, 3 validation and 3 test records in file order. It is a functional pilot, not a representative latency sample. Full mode reads all 2710 train, 145 val and 155 test records. Pilot and full outputs remain separate.

## Before submitting

The template inherits the existing Sol configuration: public partition, class QoS, four CPUs, 16 GB RAM, mamba medix environment, project at ~/Medix, existing backend/.env.sol.local key file, cached Hugging Face models and media paths from backend/medix_live_backend.sbatch. Check these paths on Sol. Do not upload or print keys. Ensure the same current backend code and dataset are already deployed; copying the runner alone does not synchronize the application.

On the Mac:

```bash
scp /Users/sairithwikk/Developer/Medix/development/evaluation/{run_dataset.py,single_question.py,trace_flame_chart.py,summarize_dataset.py,dataset_evaluation.sbatch} skukunu1@sol.asu.edu:~/Medix/development/evaluation/
ssh skukunu1@sol.asu.edu
```

On Sol:

```bash
cd "$HOME/Medix"
# Run these lightweight manifest checks in the existing medix environment:
module load mamba/latest
source activate medix
uv run --no-sync python -m development.evaluation.run_dataset --mode pilot --output /tmp/unused --dry-run
uv run --no-sync python -m development.evaluation.run_dataset --mode full --output /tmp/unused --dry-run
sbatch --test-only development/evaluation/dataset_evaluation.sbatch
# Submit only after checking cache paths and the test-only result:
sbatch --export=ALL,MEDIX_EVAL_MODE=pilot development/evaluation/dataset_evaluation.sbatch
squeue -u "$USER"
```

Job logs are medix-evaluation-JOB_ID.out/.err. Pilot results are ~/Medix/data/performance/sol-pilot-v1/.

## Analyze on the Mac

After the pilot finishes (or stops), copy the recorded results:

```bash
scp -r skukunu1@sol.asu.edu:~/Medix/data/performance/sol-pilot-v1 /Users/sairithwikk/Developer/Medix/data/performance/
cd /Users/sairithwikk/Developer/Medix
uv run --no-project --with plotly python development/evaluation/summarize_dataset.py data/performance/sol-pilot-v1
open data/performance/sol-pilot-v1/analysis.html
```

Inspect results.jsonl, backend.jsonl, response bodies and sessions.jsonl. Match backend spans to client results by request_id. A trace may be absent for interrupted work; never invent it. Check that all 20 outcomes are recorded, answers/citations are plausible, HTTP errors are understood and traces persist before progressing. Provider usage/cost is null because the current adapter does not retain token usage; do not report zero cost or a reliable cost estimate from these files.

## Full run, only after pilot review

On Sol:

```bash
cd "$HOME/Medix"
sbatch --test-only --export=ALL,MEDIX_EVAL_MODE=full development/evaluation/dataset_evaluation.sbatch
sbatch --export=ALL,MEDIX_EVAL_MODE=full development/evaluation/dataset_evaluation.sbatch
```

This uses the template's two-hour allocation, not an estimate that all 3010 questions will finish in two hours. Use pilot measurements to choose an allowed longer wall time or explicitly resume across allocations. Keep protocol and output directory unchanged. No job is submitted automatically.

## Resume, without automatically retrying outcomes

After the old job is fully stopped:

```bash
sbatch --export=ALL,MEDIX_EVAL_MODE=pilot,MEDIX_EVAL_RESUME=1 development/evaluation/dataset_evaluation.sbatch
# For the full run instead:
sbatch --export=ALL,MEDIX_EVAL_MODE=full,MEDIX_EVAL_RESUME=1 development/evaluation/dataset_evaluation.sbatch
```

Results are flushed after each request. Recorded answered/abstained/error/timeout outcomes are skipped on resume. A started request without a final client record is recorded as interrupted and skipped; its outcome is unknown, not assumed successful. A truncated JSONL line causes a parsing failure for manual audit rather than silently discarding data. A file lock prevents concurrent runners writing the same directory. Different output directories are separate experiments; do not submit duplicates.

Retries are not implemented by this runner. Preserve these original outcomes and use a separately identified retry manifest/attempt number if retries are needed later. A client timeout stops the batch to avoid overlapping work. Coverage complete means every question has an outcome, not every question answered successfully.

## Reading the graphs

- Single-request component timelines: where each recorded operation ran; inclusive parents overlap children.
- Histogram: number of questions in each latency range.
- ECDF: fraction of requests completed by a given time.
- Outcome counts: answered, abstained, errors, timeouts, interrupted attempts.
- Execution-order scatter: drift, slow requests, first requests and timeouts. Timeout durations are censored observations, not completion times.
- Summary JSON: mean, median, p95 (linear interpolation), maximum and counts, separately by split/outcome for subsequent requests. Pilot p95 is unstable; do not overinterpret it.

Latency is useful for systems research, but it does not establish answer quality. Report reference-video matching, temporal localization and answer/citation review separately. Test-set measurements must not be used to tune retrieval thresholds. Next.js will be a separate instrumented experiment; request IDs alone do not synchronize clocks across machines.
