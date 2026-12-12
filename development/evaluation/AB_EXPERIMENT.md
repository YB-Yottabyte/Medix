# A/B experiment: overlap clip encoding with the LLM call

## What changes

Before (`MEDIX_CLIP_MODE=inline`, the default): the evidence MP4 clip is re-encoded with
libx264 before the answer is generated. The language model never reads the clip, but the
encode sits on the critical path. In the 3,010-question run, `video.clip_extract` had a
median of 0.21 s and a p95 of 12.1 s.

After (`MEDIX_CLIP_MODE=overlap`): the same preflight checks run inline (the source video
exists and the clip end is within its duration). The encode then runs in a background
thread while the remote LLM call is in flight. The response waits for the clip
(`evidence.clip_wait`) before returning, so every response still carries a finished clip
and bundle manifest. If a late encode fails, that candidate is dropped and the next video
is tried, matching inline behaviour.

Answers, citations and clips are unchanged by design. `development/tests/test_clip_overlap.py`
checks this, including the late-failure fallback and trace propagation.

## Design

- **Paired and interleaved.** Each question goes to both arms, one after the other, never at
  the same time. Which arm goes first is randomized with an equal split (seed 572).
- **Two backend processes, one per arm.** Each has its own artifact folder and `backend.jsonl`,
  and they share the warm feature cache from the full run.
- **Warm-ups.** Each arm gets 3 unscored warm-up questions taken from the end of the train split.
- **Effective-settings guard.** The runner aborts if the two arms report different effective
  settings (via `/api/health`) for anything except `clip_mode`.
- **Saved responses.** Every `response.json` is kept, so temporal IoU can be scored.
- **Splits.** Validation plus test (300 questions, 600 requests). Expect about 2.5 h after a
  ~13 min startup.

## Deploy to Sol

Copy the whole backend so both arms run exactly the local code:

```bash
rsync -av --exclude __pycache__ /Users/sairithwikk/Developer/Medix/backend/ skukunu1@sol.asu.edu:~/Medix/backend/
rsync -av /Users/sairithwikk/Developer/Medix/development/evaluation/{run_ab.py,summarize_ab.py,paper_figures.py,single_question.py,ab_evaluation.sbatch} skukunu1@sol.asu.edu:~/Medix/development/evaluation/
```

Check the path variables before submitting. The full run's `protocol.json` shows
`MEDIX_TRANSCRIPT_CACHE=/home/skukunu1/Medix/evaluation/results/...`, which is not the
template default, so export the same paths you used for that run.

## Run on Sol

```bash
cd "$HOME/Medix"
module load mamba/latest && source activate medix
uv run --no-sync python -m development.evaluation.run_ab --output /tmp/unused --dry-run
sbatch --test-only --export=ALL,MEDIX_EVAL_MODE=pilot development/evaluation/ab_evaluation.sbatch
sbatch --export=ALL,MEDIX_EVAL_MODE=pilot development/evaluation/ab_evaluation.sbatch
# Review the pilot (10 questions, 20 requests), then:
sbatch --export=ALL,MEDIX_EVAL_MODE=full development/evaluation/ab_evaluation.sbatch
# If the job stops early, resume into the same folder:
sbatch --export=ALL,MEDIX_EVAL_MODE=full,MEDIX_EVAL_RESUME=1 development/evaluation/ab_evaluation.sbatch
```

## Analyze on the Mac

```bash
scp -r skukunu1@sol.asu.edu:~/Medix/data/performance/ab-clip-full-v1 /Users/sairithwikk/Developer/Medix/data/performance/
cd /Users/sairithwikk/Developer/Medix
uv run --no-project --with matplotlib --with numpy python -m development.evaluation.summarize_ab data/performance/ab-clip-full-v1
```

Outputs go to `analysis/`: `summary.json`, `table_ab.tex`, `fig_ab_latency.*` and
`fig_ab_stages.*`.

## What to report, and what not to claim

- **Primary result:** the paired median difference (after minus before), with its
  video-clustered 95% interval, plus the p95 reduction.
- **Mechanism check:** the critical-path `evidence.extract` time should fall, `evidence.clip_wait`
  should stay small, and `model.voyager` should not change (it is the control).
- **Agreement:** same selected video and same outcome. Any disagreement comes from remote-LLM
  nondeterminism, not from the change.
- **What the saving can't exceed:** this optimization only removes the clip encode from the
  critical path. The remote LLM call is still about 60% of latency, so don't present this as
  fixing the largest bottleneck. It fixes the largest one the backend controls.
- **Scope:** latency comes from one Sol node with warm feature caches, so it is not a
  cold-start measurement.

Local smoke test (Mac, 2 validation questions, real Voyager): critical-path `evidence.extract`
fell from 1.4–5.1 s (inline) to 0.06–0.15 s (overlap). The clip encode took the same time but
was hidden behind the LLM call, and `evidence.clip_wait` was ≤ 0.01 s. That is n = 2, so it
only shows the mechanism works; it is not a result.
