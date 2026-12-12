<div align="center">

# Medix: Evidence-Grounded Answers from Medical How-To Videos

[![CI](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml/badge.svg)](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Node](https://img.shields.io/badge/Node-22%2B-339933?style=flat-square&logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-frontend-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue?style=flat-square)](LICENSE)

[**Quick Start**](#quick-start) · [**Results**](#results) · [**Key Components**](#key-components) · [**Configuration**](#configuration) · [**Experiments**](#reproducing-the-experiments) · [**Project Structure**](#project-structure) · [**FAQ**](#faq)

</div>

Ask Medix how to do a first-aid or care procedure and it answers with a short, checked set of steps and the
moment in a real instructional video that shows each step. Medix searches the 852 available MedVidQA videos, finds the
matching moment in the transcript, lets a learned selector choose the source video, and only states what
that evidence supports. When it is not confident the video is right, it says so.

> [!WARNING]
> Medix is a research prototype for education and research. It is not a medical device and must not
> replace professional medical care or emergency services.

---

### News

> **[Dec 2026]** Learned source selector (fine-tuned reranker + 12 features) picks the right video for
> 65.5% of validation questions, up from 58.6%. A confidence gate with a finite-sample guarantee
> (Learn-then-Test) marks which answers to trust.
>
> **[Oct 2026]** Production setup: API token authentication, request limits, a readiness probe, a
> private clip proxy, and Docker, Render and Vercel configurations.

---

## Overview

<p align="center">
  <img src="development/figures/medix_pipeline_paper.svg" alt="Medix pipeline" width="100%">
  <br><em>Prepared once (top): transcripts, chunk embeddings and the selector. Per question (bottom): safety
  filter, video search, moment finding, source selection and the confidence gate, then a grounded answer
  with the clip.</em>
</p>

| | Typical video RAG | Medix |
|---|---|---|
| **Which video** | Top search hit | Learned selector over a 20-video pool, trained on 2,710 questions |
| **Which moment** | Whole video or a fixed window | Transcript windows ranked against the question; clip cut at cue boundaries |
| **What it says** | Whatever the model writes | Each claim checked against the cited cues or a dated medical reference |
| **When unsure** | Answers anyway | Confidence gate: warns, or abstains and names the two closest videos |
| **Emergencies** | Same path as any question | Safety filter: how-to first aid is answered with an emergency notice; acute emergencies get only the notice to call emergency services |

---

## Results

Share of questions whose chosen video is the reference video (MedVidQA, 2,710 train / 145 validation
questions; train numbers are out of fold). All methods see the same candidates.

| Method | Train | Val |
|---|---:|---:|
| Search, first result | 52.7 | 56.6 |
| BM25 (title + transcript), first result | 55.6 | 57.9 |
| MiniLM reranker, fine-tuned | 55.9 | 56.6 |
| Selector with stock reranker (v1) | 56.6 | 58.6 |
| **Selector with fine-tuned reranker (v2)** | **61.3** | **65.5** |

With the confidence gate at τ = 0.9928 (chosen on train so that, with 90% confidence, at most 10% of
confident answers cite the wrong video), Medix is confident on 35% of validation questions and right on
92.2% of those (95% CI 81.5–96.9%). Ablations, calibration and significance tests are in
`development/evaluation/` (see [Reproducing the experiments](#reproducing-the-experiments)).

---

## Quick Start

### Requirements

- [uv](https://docs.astral.sh/uv/) (manages Python 3.12 and the locked environment)
- Node 22+ with `corepack` (pnpm 10) for the frontend
- FFmpeg for cutting evidence clips
- An ASU Research Computing Voyager key for Qwen text and vision models (`ASU_RC_API_KEY`)

### Installation

```bash
git clone https://github.com/YB-Yottabyte/Medix.git
cd Medix

uv sync --frozen --group dev                  # backend + dev tools
uv sync --frozen --extra speech --group dev   # optional: local Kokoro speech for Listen
```

Create the private config files (both are gitignored):

```bash
cp backend/config.example.yaml backend/config.yaml
cp backend/.env.example backend/.env          # then set ASU_RC_API_KEY
```

### Run the backend

```bash
uv run --env-file backend/.env --no-sync python -m backend.app
curl http://localhost:5001/api/health
```

Interactive API docs are at `http://localhost:5001/docs`. Grounded answers need cached transcripts and
videos; see [development/evaluation/README.md](development/evaluation/README.md) for preparing them.
Without them the API starts in a degraded state and abstains.

### Run the frontend

```bash
cd frontend
cp .env.example .env.local                    # keep MEDIX_API_URL=http://127.0.0.1:5001
corepack pnpm install --frozen-lockfile
corepack pnpm db:migrate
corepack pnpm dev
```

### Ask a question

```bash
curl -X POST http://localhost:5001/api/query \
  -H "Content-Type: application/json" \
  -d '{"query":"How to perform CPR on a child?"}'
```

The response contains the answer or an abstention, the chosen video, clip and timestamps, transcript
citations, a confidence value, `low_confidence` when the gate applies, and the evidence-bundle id.

---

## Key Components

| Component | Location | Role |
|---|---|---|
| API | `backend/api/`, `backend/application.py` | FastAPI routes, schemas, token auth, request limits |
| Pipeline | `backend/services/`, `backend/research_pipeline.py` | Orchestrates search → moment → selection → answer |
| Video search | `backend/video_retrieval/` | Title and transcript-passage retrieval over the catalog |
| Moment finding | `backend/temporal_localization/` | Ranks transcript windows; optional CLIP check |
| Source selector | `backend/selection/` | Learned selector (v1, v2) and confidence gate |
| Evidence | `backend/evidence/`, `backend/video_processing/` | Evidence bundles and clip extraction |
| Generation | `backend/generation/` | Structured Voyager generation and support validation |
| Integrations | `backend/adapters/` | Model, transcript, speech and storage providers |
| Chat answers | `frontend/lib/ai/` | Response composition, claim checking, medical references |
| Web app | `frontend/app/`, `frontend/components/` | Next.js chat, clips, voice and docs pages |

### API routes

| Route | Purpose |
|---|---|
| `GET /api/health` | Pipeline status and the settings in effect |
| `GET /api/ready` | Readiness probe: 503 until models are loaded |
| `POST /api/query` | Grounded answer or abstention for a text question |
| `POST /api/multimodal/query` | Same, with a validated image observation as extra retrieval context |
| `POST /api/tts` | 24 kHz WAV from local Kokoro speech |
| `GET /api/artifacts/{path}` | Generated clips and evidence artifacts |

---

## Configuration

Video selection is set with environment variables. Defaults were chosen on the training questions.

| Setting | Default | Effect |
|---|---|---|
| `MEDIX_SELECTION_RETRIEVAL_WEIGHT` | `0.8` | Weight of the search score against the moment score when the selector is off |
| `MEDIX_CLIP_RERANK` | `off` | CLIP image check; changed 21 of 2,710 choices for ~0.9 s per question |
| `MEDIX_SOURCE_SELECTOR` | `off` | `on` loads selector v2 (`backend/selection/source_selector_v2.json`); a path loads another selector. Needs `MEDIX_CLIP_RERANK=off` |
| `MEDIX_CONFIDENCE_GATE` | `off` | `on` uses the selector's stored cutoff (v2: 0.9928, Learn-then-Test); a number sets it directly |
| `MEDIX_CONFIDENCE_GATE_MODE` | `warn` | `warn`: answer with a caution and set `low_confidence`. `abstain`: show no clip and name the two closest videos |

Selector v2 needs its fine-tuned reranker, which is not in git. Copy the output of
`development/evaluation/finetune_reranker.sbatch` to `data/models/medvidqa-reranker-minilm-v1`; if it is
missing, startup reports where it was expected. `/api/health` shows the values in effect under
`canonical_pipeline.effective`.

Other settings: `MEDIX_VISION_PROVIDER` (`voyager` or `disabled`), `MEDIX_API_TOKEN` (shared secret
between frontend and backend), `MEDIX_SAFETY_POLICY` (`v2` default, `v1` reproduces the original refusals), and `KOKORO_VOICE`, `KOKORO_LANG_CODE`, `KOKORO_SPEED` for speech.

---

## Reproducing the Experiments

The selection experiments run on cached features from the full MedVidQA collection (produced on the Sol
cluster with the `.sbatch` jobs in `development/evaluation/`). Each script prints its options with `--help`.

| Step | Script |
|---|---|
| Score candidates per question | `measure_selection.py` |
| Fine-tune the MiniLM reranker | `finetune_reranker.py` (`finetune_reranker.sbatch`) |
| Train and compare selectors | `learn_selector.py` |
| BM25 baseline | `bm25_baseline.py` |
| Ablations | `selector_ablations.py` |
| Gate threshold, guarantee and calibration | `gate_guarantee.py` |
| Paired significance tests | `paired_stats.py` |

```bash
uv run --no-sync python development/evaluation/gate_guarantee.py --help
```

Frozen outputs live under `development/evaluation/results/`. Dataset cleaning and resource recovery
scripts are in `development/scripts/`.

---

## Project Structure

```text
Medix/
├── backend/            # FastAPI service and the evidence pipeline
│   ├── api/            # routes, schemas, security
│   ├── selection/      # learned selector and confidence gate
│   └── ...             # retrieval, localization, evidence, generation, adapters
├── frontend/           # Next.js chat app (AI SDK, Auth.js, Drizzle, Postgres)
├── data/               # video catalog and supported-video collection
├── MedVidQA/           # source dataset (train / val / test)
├── development/
│   ├── evaluation/     # experiments, Sol jobs, frozen results
│   ├── figures/        # pipeline figures and their builders
│   ├── scripts/        # dataset and resource preparation
│   ├── tests/          # backend tests
│   └── docs/           # architecture, deployment, research notes
├── Dockerfile          # backend container image
├── vercel.json         # Vercel services: container API + Next.js frontend
└── pyproject.toml      # Python dependencies and tool settings (uv.lock pins them)
```

---

## FAQ

<details>
<summary><b>How do I run all the checks that CI runs?</b></summary>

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
<summary><b>How is the chat answer built and checked?</b></summary>

The backend finds and localizes the video evidence and applies its safety and grounding gates. The
frontend (`frontend/lib/ai/medical-follow-up.ts`) then picks a minimal set of relevant video cues, writes
the answer from those cues and from small, dated NHS and St John Ambulance summaries
(`medical-knowledge.ts`), and runs a second model pass that checks each claim's support, scope and
completeness. An incomplete draft gets at most one repair. Only video-supported claims get clickable
timestamps. Verification is not clinical review, and the reference library covers only bandages,
cuts and bleeding, injury warning signs and thermal burns.
</details>

<details>
<summary><b>What happens without the Voyager key or the video files?</b></summary>

With `MEDIX_VISION_PROVIDER=disabled` the backend runs text-only. Without `ASU_RC_API_KEY`, Voyager
generation cannot start. Missing catalogs or models put `/api/health` in `degraded` and queries return
HTTP 503; missing evidence for a chosen video produces an abstention.
</details>

<details>
<summary><b>How do I run the backend on Sol?</b></summary>

Submit `sbatch backend/medix_live_backend.sbatch`, tunnel the compute node to a local port (for example
5002), and set the frontend's `MEDIX_API_URL=http://127.0.0.1:5002`.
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
