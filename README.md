<div align="center">

# Medix: Evidence-Grounded Answers from Medical How-To Videos

[![CI](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml/badge.svg)](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Node](https://img.shields.io/badge/Node-22%2B-339933?style=flat-square&logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-frontend-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue?style=flat-square)](LICENSE)

[**Quick Start**](#quick-start) · [**How It Works**](#how-a-question-is-answered) · [**Results**](#results) · [**Configuration**](#configuration) · [**Experiments**](#reproducing-the-experiments) · [**Project Structure**](#project-structure) · [**FAQ**](#faq)

</div>

A caregiver who asks how to do a procedure is best helped by **seeing it done**: the right moment in a
trustworthy instructional video, with the steps spelled out. Video question-answering systems can find
a plausible video, but they often **pick the wrong one and give no sign that they are unsure**. Medix
treats this as a **source selection problem**: it learns which candidate video actually answers the
question, attaches a confidence gate with a finite-sample error guarantee, and only states what the
chosen video's transcript supports.

> [!WARNING]
> Medix is a research prototype for education and research. It is not a medical device and must not
> replace professional medical care or emergency services.

---

### News

> **[Dec 2026]** Learned source selector released: right video for **65.5%** of validation questions,
> up from 58.6%. A Learn-then-Test confidence gate marks the answers to trust (92.2% right on the 35% it
> is confident about).
>
> **[Oct 2026]** Production setup: API token authentication, request limits, a readiness probe, a
> private clip proxy, and Docker, Render and Vercel configurations.

---

## Overview

<p align="center">
  <img src="development/figures/medix_pipeline_paper.svg" alt="Medix pipeline" width="100%">
  <br><em>Top: prepared once (transcripts, chunk embeddings, selector training). Bottom: what happens for
  each question, from the safety filter to the grounded answer with its clip.</em>
</p>

- **Answers from video evidence:** every claim cites transcript cues from the chosen video, and the
  reply comes with a clip cut at those cues.
- **Learned source selection:** a fine-tuned reranker and 12 search, moment and rank features choose
  one video from a pool of 20 candidates.
- **Knows when it is unsure:** a confidence gate either warns or abstains, with at most 10% wrong
  sources among confident answers (with 90% confidence).
- **Safety first:** emergencies get the call-emergency-services notice; personal diagnosis requests
  are declined.
- **Full web app:** Next.js chat with clips, image input, voice answers and docs pages, backed by a
  FastAPI service.

| | Typical video QA | Medix |
|---|---|---|
| **Which video** | Top search hit | Learned selector over 20 candidates, trained on 2,710 questions |
| **Which moment** | Whole video or a fixed window | 90-second transcript windows ranked against the question |
| **What it says** | Whatever the model writes | Each claim checked against cited cues or a dated medical reference |
| **When unsure** | Answers anyway | Warns, or abstains and names the two closest videos |

---

## Quick Start

### Installation

You need [uv](https://docs.astral.sh/uv/), Node 22+ with `corepack`, and FFmpeg.

```bash
git clone https://github.com/YB-Yottabyte/Medix.git
cd Medix

uv sync --frozen --group dev                  # backend + dev tools (Python 3.12 from .python-version)
uv sync --frozen --extra speech --group dev   # + local Kokoro speech for the Listen button
```

Use `uv run` for every Python command; there is no need to activate `.venv` or use `pip`.

### Set your keys

Answers are written by Qwen 3.5 (27B) on ASU Research Computing's Voyager service. Copy the two
example files; both copies are gitignored, so keys never reach the repository:

```bash
cp backend/config.example.yaml backend/config.yaml
cp backend/.env.example backend/.env
```

Then set your key in `backend/.env`:

```bash
ASU_RC_API_KEY=...
MEDIX_API_TOKEN=          # optional locally; the same secret on backend and frontend in production
```

### Prepare the evidence

The catalog and the supported-video list ship with the repository. Transcripts, videos and the
selector's reranker are too large for git and are built locally:

```text
data/
├── medvidqa_video_catalog.json        # one document per video (in git)
├── supported_video_collection.json    # videos with local evidence (in git)
├── transcript_cache/<video_id>.json   # development.scripts.cache_medvidqa_transcripts
├── video_cache/<video_id>.mp4         # development.scripts.cache_medvidqa_videos
└── models/
    └── medvidqa-reranker-minilm-v1/   # fine-tuned reranker for selector v2 (optional)
```

The cache commands are listed in
[development/evaluation/README.md](development/evaluation/README.md#end-to-end-retrieval-localization-and-evidence).
Without the evidence, the API still starts: `/api/health` reports `degraded` and questions get an
abstention instead of an answer.

### Demonstration

Start the backend with the learned selector and the confidence gate turned on:

```bash
MEDIX_SOURCE_SELECTOR=on MEDIX_CONFIDENCE_GATE=on \
  uv run --env-file backend/.env --no-sync python -m backend.app
```

Ask a question:

```bash
curl -X POST http://localhost:5001/api/query \
  -H "Content-Type: application/json" \
  -d '{"query":"How to perform CPR on a child?"}'
```

The reply is a JSON object. The fields you will use most:

| Field | Meaning |
|---|---|
| `status`, `response` | Whether Medix answered or abstained, and the answer text |
| `video_id`, `video_url`, `clip_url` | The chosen video and the extracted clip |
| `start_seconds`, `end_seconds` | Where the evidence is in the video |
| `claims`, `citations` | Each claim with the transcript cues that support it |
| `confidence`, `low_confidence` | Selector confidence, and whether it is below the gate |
| `safety_disposition`, `abstention_reason` | Why a question was restricted or not answered |

Interactive API docs are at `http://localhost:5001/docs`.

### How a question is answered

Each step lives in its own module, so it can be tested and swapped on its own.

**1. Safety filter** (`backend/services/pipeline.py`). How-to first-aid questions go ahead with an
emergency notice attached; acute emergencies ("my baby is choking") get only the notice to call
emergency services; personal diagnosis requests are declined.

**2. Video search** (`backend/video_retrieval/`). At startup Medix embeds one title-and-author document
per video with MiniLM. A question is matched against those documents and against short transcript
passages, combining semantic similarity with word overlap.

**3. Moment finding** (`backend/temporal_localization/`). For each candidate video, 90-second transcript
windows (45-second stride) are scored against the question; the best window is the candidate moment.

**4. Source selection** (`backend/selection/`). The selector scores each of the top 20 candidates with
logistic regression over 12 features: search and window scores, a fine-tuned MiniLM reranker score,
ranks, and each score relative to the best candidate. The highest-scoring video is chosen. With the
selector off, Medix ranks the top 5 by `0.8 × search score + 0.2 × moment score`.

**5. Confidence gate** (`backend/selection/`, `backend/services/grounded_qa.py`). If the selector's probability is below
τ = 0.9928, the answer is flagged: in `warn` mode the reply opens with a caution and names another
close match; in `abstain` mode no clip is shown and Medix names the two closest videos.

**6. Grounded answer** (`backend/generation/`, `backend/video_processing/`). Qwen writes structured
claims, and each must cite transcript cues from the chosen moment and share enough words with them.
An answer that fails this check is rejected (Medix may try one other already-scored video); with no
supported claims it abstains. FFmpeg cuts the clip from the chosen moment.

The web app adds one more pass (`frontend/lib/ai/medical-follow-up.ts`): it writes the chat reply from
the video cues and small, dated NHS and St John Ambulance summaries, then checks every claim again.

### Run the web app

```bash
cd frontend
cp .env.example .env.local                    # keep MEDIX_API_URL=http://127.0.0.1:5001
corepack pnpm install --frozen-lockfile
corepack pnpm db:migrate                      # needs Postgres (POSTGRES_URL)
corepack pnpm dev                             # http://localhost:3000
```

---

## Results

Share of questions whose chosen video is the reference video on MedVidQA (2,710 train questions, out of
fold; 145 validation questions). All methods choose from the same candidates.

| Method | Train | Val |
|---|---:|---:|
| Search, first result | 52.7 | 56.6 |
| BM25 (title + transcript), first result | 55.6 | 57.9 |
| MiniLM reranker, fine-tuned | 55.9 | 56.6 |
| Selector with stock reranker (v1) | 56.6 | 58.6 |
| **Selector with fine-tuned reranker (v2)** | **61.3** | **65.5** |

**Confidence gate.** The threshold τ = 0.9928 was chosen on train with Learn-then-Test so that, with
90% confidence, at most 10% of confident answers cite the wrong video.

| Split | Confident | Right when confident |
|---|---:|---:|
| Train | 29.1% | 91.8% |
| Validation | 35.2% (51 of 145) | 92.2% (95% CI 81.5–96.9) |

Ablations, calibration and paired significance tests are produced by the scripts in
[Reproducing the experiments](#reproducing-the-experiments).

---

## Configuration

Video selection is controlled by environment variables. Defaults were chosen on the training questions.

| Setting | Default | Effect |
|---|---|---|
| `MEDIX_SOURCE_SELECTOR` | `off` | `on` loads selector v2 (`backend/selection/source_selector_v2.json`); a path loads another selector |
| `MEDIX_CONFIDENCE_GATE` | `off` | `on` uses the selector's stored threshold (v2: 0.9928); a number sets it directly |
| `MEDIX_CONFIDENCE_GATE_MODE` | `warn` | `warn`: answer with a caution and `low_confidence: true`. `abstain`: no clip; name the two closest videos |
| `MEDIX_SELECTION_RETRIEVAL_WEIGHT` | `0.8` | Search-score weight when the selector is off |
| `MEDIX_CLIP_RERANK` | `off` | CLIP image check (~0.9 s per question); must be `off` with the selector |
| `MEDIX_SAFETY_POLICY` | `v2` | `v1` reproduces the original policy that refused any emergency wording |
| `MEDIX_VISION_PROVIDER` | `voyager` | `disabled` runs text-only |

`/api/health` lists the values in effect under `canonical_pipeline.effective`. Speech is set with
`KOKORO_VOICE`, `KOKORO_LANG_CODE` and `KOKORO_SPEED`.

<details>
<summary><b>API routes</b></summary>

| Route | Purpose |
|---|---|
| `GET /api/health` | Pipeline status and the settings in effect |
| `GET /api/ready` | Readiness probe: HTTP 503 until the models are loaded |
| `POST /api/query` | Grounded answer or abstention for a text question |
| `POST /api/multimodal/query` | Same, with an image observation as extra retrieval context |
| `POST /api/tts` | 24 kHz WAV from local Kokoro speech |
| `GET /api/artifacts/{path}` | Generated clips and evidence artifacts |

</details>

---

## Reproducing the Experiments

The selection experiments run on candidate features computed over the full MedVidQA collection, produced
on ASU's Sol cluster with the `.sbatch` jobs in `development/evaluation/`. Every script prints its
options with `--help`.

| Step | Script in `development/evaluation/` | Output |
|---|---|---|
| 1. Score candidates for every question | `measure_selection.py` (`measure_selection.sbatch`) | per-question candidate features |
| 2. Fine-tune the MiniLM reranker | `finetune_reranker.py` (`finetune_reranker.sbatch`) | reranker weights |
| 3. Train and compare selectors | `learn_selector.py` | `source_selector_v2.json` |
| 4. BM25 baseline | `bm25_baseline.py` | `results/bm25_baseline/` |
| 5. Ablations | `selector_ablations.py` | `results/selector_ablations/` |
| 6. Gate threshold, guarantee, calibration | `gate_guarantee.py` | `results/gate_guarantee/` |
| 7. Paired significance tests | `paired_stats.py` | console report |

```bash
uv run --no-sync python development/evaluation/gate_guarantee.py --help
```

Dataset cleaning and resource recovery scripts are in `development/scripts/`.

---

## Project Structure

```text
Medix/
├── backend/                 # FastAPI service and the evidence pipeline
│   ├── api/                 #   routes, schemas, token auth, request limits
│   ├── services/            #   pipeline orchestration and safety filter
│   ├── video_retrieval/     #   step 2: video search
│   ├── temporal_localization/  # step 3: moment finding
│   ├── selection/           #   steps 4-5: learned selector and confidence gate
│   ├── generation/          #   step 6: structured answers and support checks
│   ├── evidence/, video_processing/  # evidence bundles and clip cutting
│   └── adapters/            #   model, transcript, speech and storage providers
├── frontend/                # Next.js chat app (AI SDK, Auth.js, Drizzle, Postgres)
├── data/                    # video catalog and supported-video list
├── MedVidQA/                # source dataset: train / val / test questions
├── development/
│   ├── evaluation/          # experiments, Sol jobs, frozen results
│   ├── figures/             # pipeline figures and their builders
│   ├── scripts/             # dataset and resource preparation
│   ├── tests/               # backend tests
│   └── docs/                # architecture, deployment and research notes
├── Dockerfile               # backend container image
├── vercel.json              # Vercel: container API + Next.js frontend
└── pyproject.toml           # Python dependencies and tool settings (pinned in uv.lock)
```

---

## FAQ

<details>
<summary><b>How do I run the same checks as CI?</b></summary>

```bash
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen python -m pytest
cd frontend
corepack pnpm exec biome check .
corepack pnpm typecheck
corepack pnpm test:unit
corepack pnpm build
```

CI also runs database migrations against a fresh Postgres, audits dependencies and builds the backend
image.
</details>

<details>
<summary><b>Why does Medix abstain on my question?</b></summary>

`abstention_reason` in the reply says why. The usual causes: the chosen video's transcript or file is
not cached locally, no transcript cue supports an answer, the confidence gate is in `abstain` mode and
the selector is unsure, or the safety filter restricted the question.
</details>

<details>
<summary><b>Can I run it without the Voyager key?</b></summary>

Not for written answers: generation and image observations use Voyager. `MEDIX_VISION_PROVIDER=disabled`
removes the image step. The `extractive` answer model in `backend/config.yaml` is a research baseline
that quotes the transcript without a language model.
</details>

<details>
<summary><b>How does the chat reply differ from the API answer?</b></summary>

The API returns the grounded answer from step 6. The web app rewrites it as a chat reply that may also
use small, dated NHS and St John Ambulance summaries (bandages, cuts and bleeding, injury warning signs,
thermal burns), then checks every claim's support, scope and completeness, with at most one repair.
Only video-supported claims get clickable timestamps. This checking is not clinical review.
</details>

<details>
<summary><b>How do I run the backend on Sol?</b></summary>

Submit `sbatch backend/medix_live_backend.sbatch`, tunnel the compute node to a local port such as 5002,
and set the frontend's `MEDIX_API_URL=http://127.0.0.1:5002`.
</details>

<details>
<summary><b>How is it deployed?</b></summary>

Vercel runs the backend container from the root `Dockerfile` and the Next.js frontend as two services
(`vercel.json`). Render is supported through `backend/config.render.yaml`. See
[development/docs/DEPLOYMENT.md](development/docs/DEPLOYMENT.md).
</details>

---

## Citation

If Medix is useful in your work, please cite the repository:

```bibtex
@software{medix2026,
  title  = {Medix: Evidence-Grounded Answers from Medical How-To Videos},
  author = {Kukunuri, Sai Rithwik},
  year   = {2026},
  url    = {https://github.com/YB-Yottabyte/Medix}
}
```

---

## Acknowledgements

Medix uses the [MedVidQA](https://github.com/deepaknlp/MedVidQACL) dataset and TREC 2024 MedVidQA
judgments, the [Vercel Chatbot](https://github.com/vercel/chatbot) template for the frontend
(Apache 2.0, see `frontend/LICENSE`), [Sentence-Transformers](https://www.sbert.net/) models,
[Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) for speech, and ASU Research Computing
(Sol and Voyager). Each keeps its own license.

---

## License

Released under the [Apache 2.0 License](LICENSE).
