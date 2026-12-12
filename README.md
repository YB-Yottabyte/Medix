<div align="center">

# Medix: Evidence-Grounded Answers from Medical How-To Videos

[![CI](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml/badge.svg)](https://github.com/YB-Yottabyte/Medix/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Node](https://img.shields.io/badge/Node-22%2B-339933?style=flat-square&logo=nodedotjs&logoColor=white)](https://nodejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-frontend-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue?style=flat-square)](LICENSE)

[**What Is Medix**](#what-is-medix) · [**Quick Start**](#quick-start) · [**How It Works**](#how-a-question-is-answered) · [**Results**](#results) · [**Settings**](#settings) · [**Project Structure**](#project-structure) · [**FAQ**](#faq)

</div>

> [!WARNING]
> Medix is a research prototype for learning and research.
> It is **not** a medical device. Do not use it in place of a doctor or emergency services.

## What Is Medix

Medix answers questions like **"How do I bandage a cut?"** or **"How do I do CPR on a child?"**

Instead of only writing text, it shows you **the exact moment in a real instructional video** where the
step is done, together with a short list of steps.

**The problem it solves.** Many video question-answering systems can find *a* related video.
But they often pick **the wrong video**, and they never tell you when they are unsure.

**What Medix does differently.**

1. It **learns which video really answers the question**, instead of trusting the top search result.
2. It **tells you when it is unsure**, using a confidence check with a measured error rate.
3. It **only says what the video supports.** Every step in the answer points to the lines in the
   video's transcript that back it up.

### News

> **[Dec 2026]** New learned video picker. It chooses the right video for **65.5%** of test-style
> (validation) questions, up from 58.6%. A new confidence check marks the answers you can trust: when it
> is confident, it is right **92%** of the time.
>
> **[Oct 2026]** Ready for deployment: login tokens between the app and the API, request limits, a
> health check for servers, private video clips, and setups for Docker, Render and Vercel.

---

## Overview

<p align="center">
  <img src="development/figures/medix_pipeline_paper.svg" alt="Medix pipeline" width="100%">
  <br><em>Top row: work done once, ahead of time. Bottom row: what happens each time someone asks a
  question.</em>
</p>

**In one sentence:** Medix searches about 850 medical how-to videos, finds the best moment in each, picks
the most likely video, checks how sure it is, and writes an answer that only uses what that video says.

| | A typical video Q&A system | Medix |
|---|---|---|
| **Which video?** | The top search result | A trained model picks from the top 20 candidates |
| **Which part of the video?** | The whole video, or a fixed chunk | The 90-second stretch of transcript that best matches the question |
| **What does it say?** | Whatever the language model writes | Only claims that the video transcript (or a trusted medical guide) supports |
| **What if it is unsure?** | It answers anyway | It warns you, or it says "I'm not sure" and shows the two closest videos |

### Words used in this README

| Word | Meaning here |
|---|---|
| **Transcript** | The spoken words of a video, written out with timestamps |
| **Candidate** | One of the videos that search found for a question |
| **Selector** | The small trained model that picks one video from the candidates |
| **Reranker** | A model that reads the question and a video's text together and scores how well they match |
| **Confidence gate** | A cutoff: if the selector is less sure than this, Medix warns you or holds back the clip |
| **Abstain** | Medix chooses not to answer because it lacks good evidence |
| **Backend / frontend** | The Python server that finds answers / the website you chat in |

---

## Quick Start

Follow these steps in order. Each command is meant to be run from the main `Medix` folder unless it
says otherwise.

### Step 1. Install the tools

You need three programs on your computer:

- **[uv](https://docs.astral.sh/uv/)** – installs Python and the project's Python packages for you
- **[Node.js 22 or newer](https://nodejs.org/)** – runs the website (it includes `corepack`, which
  provides the `pnpm` package manager)
- **[FFmpeg](https://ffmpeg.org/download.html)** – cuts short clips out of videos

### Step 2. Download Medix and its packages

```bash
git clone https://github.com/YB-Yottabyte/Medix.git
cd Medix

uv sync --frozen --group dev
```

The last command creates a private Python environment in `.venv/` with the exact versions this project
was tested with. You do not need to activate it. Just put `uv run` in front of Python commands.

Want the **Listen** button that reads answers aloud? Install the optional speech model too:

```bash
uv sync --frozen --extra speech --group dev
```

### Step 3. Add your settings and key

Medix writes its answers with the Qwen 3.5 language model, hosted on ASU Research Computing's
**Voyager** service. You need a Voyager key for this.

Copy the two example settings files:

```bash
cp backend/config.example.yaml backend/config.yaml
cp backend/.env.example backend/.env
```

Open `backend/.env` in a text editor and fill in your key:

```bash
ASU_RC_API_KEY=your-key-here
```

> [!NOTE]
> `backend/config.yaml` and `backend/.env` are ignored by git, so your key is never uploaded.
> Never paste a key into any other file.

### Step 4. Get the videos and transcripts

Medix answers from real videos, so it needs local copies of them. Some files come with the repository.
The large ones you build yourself:

```text
data/
├── medvidqa_video_catalog.json        included   one short description per video
├── supported_video_collection.json    included   the videos Medix can answer from
├── transcript_cache/<video_id>.json   you build  the video transcripts
├── video_cache/<video_id>.mp4         you build  the video files
└── models/
    └── medvidqa-reranker-minilm-v1/   download   needed only for the learned video picker
```

Download the fine-tuned reranker from Hugging Face:

```bash
uv run hf download sairithwik/medix-reranker-minilm-medvidqa --local-dir data/models/medvidqa-reranker-minilm-v1
```

The commands to build the transcripts and videos are in
[development/evaluation/README.md](development/evaluation/README.md#end-to-end-retrieval-localization-and-evidence).

If you skip this step, Medix still starts. It will just reply that it does not have the evidence to
answer.

### Step 5. Start the backend and ask a question

Start the server, with the learned video picker and the confidence gate turned on:

```bash
MEDIX_SOURCE_SELECTOR=on MEDIX_CONFIDENCE_GATE=on \
  uv run --env-file backend/.env --no-sync python -m backend.app
```

Leave that terminal running. In a **second** terminal, check that it is up:

```bash
curl http://localhost:5001/api/health
```

Now ask a question:

```bash
curl -X POST http://localhost:5001/api/query \
  -H "Content-Type: application/json" \
  -d '{"query":"How to perform CPR on a child?"}'
```

The reply is JSON. These are the fields you will look at most:

| Field | What it tells you |
|---|---|
| `status`, `response` | Whether Medix answered or abstained, and the answer text |
| `video_url`, `clip_url` | The video it chose, and the short clip it cut from it |
| `start_seconds`, `end_seconds` | Where in the video the evidence is |
| `claims`, `citations` | Each step of the answer, with the transcript lines that support it |
| `confidence`, `low_confidence` | How sure the selector is, and whether that is below the gate |
| `abstention_reason` | If Medix did not answer, why |

You can also try every request in your browser at **http://localhost:5001/docs**.

### Step 6. Start the website (optional)

The website is a chat app that talks to the backend from Step 5. It also needs a Postgres database
(set `POSTGRES_URL` in `.env.local`).

```bash
cd frontend
cp .env.example .env.local
corepack pnpm install --frozen-lockfile
corepack pnpm db:migrate
corepack pnpm dev
```

Open **http://localhost:3000** in your browser.

---

## How a Question Is Answered

Here is what happens, step by step, when you ask Medix a question. Each step lives in its own folder,
so you can read or change one part without touching the others.

#### Step 1 · Safety check

Code: `backend/services/pipeline.py`

Medix first looks at what kind of question it is.

- A how-to question about an emergency ("How do I do the Heimlich maneuver?") is answered, with a
  reminder to call emergency services.
- An emergency happening right now ("My baby is choking") gets only the message to call emergency
  services.
- A request to diagnose yourself is declined.

#### Step 2 · Search for videos

Code: `backend/video_retrieval/`

When the server starts, it turns each video's title and author into numbers that capture meaning (an
"embedding"). Your question is compared with those, and with short pieces of each transcript. The
closest videos become the **candidates**.

#### Step 3 · Find the best moment

Code: `backend/temporal_localization/`

Each candidate's transcript is cut into 90-second pieces that overlap by 45 seconds. Each piece is
scored against your question. The best-scoring piece is that video's **moment**.

#### Step 4 · Pick one video

Code: `backend/selection/`

The **selector** looks at the top 20 candidates and scores each one using 12 signals: the search score,
the moment score, a **reranker** score, their ranks, and how each compares with the best candidate. The
video with the highest score is chosen.

If the selector is turned off, Medix uses a simple rule instead: among the top 5 videos, it picks the
highest `0.8 × search score + 0.2 × moment score`.

#### Step 5 · Check confidence

Code: `backend/selection/`, `backend/services/grounded_qa.py`

If the selector's confidence is below the cutoff (0.9928), the answer is flagged:

- In **`warn`** mode (default), the reply starts with a caution and names another close video.
- In **`abstain`** mode, no clip is shown. Medix says it is not sure and names the two closest videos.

#### Step 6 · Write a checked answer

Code: `backend/generation/`, `backend/video_processing/`

The language model writes the answer as short claims. Every claim must point to transcript lines from the
chosen moment, and must share enough words with them. If the answer fails this check, Medix may try one
other candidate video. If nothing passes, it abstains. FFmpeg then cuts the video clip.

#### On the website

Code: `frontend/lib/ai/medical-follow-up.ts`

The chat app takes the backend's answer and writes a friendlier reply. It may also use short, dated
first-aid guides from the NHS and St John Ambulance. A second pass checks every claim again before you
see it.

---

## Results

We measured how often Medix picks **the video that the MedVidQA dataset lists as the answer**.

- **Train:** 2,710 questions. Each was scored by a model that did not see it during training.
- **Validation:** 145 separate questions.

All methods choose from the same candidate videos. Higher is better.

| Method | Train (%) | Validation (%) |
|---|---:|---:|
| Take the first search result | 52.7 | 56.6 |
| BM25 keyword search (title + transcript) | 55.6 | 57.9 |
| Fine-tuned reranker on its own | 55.9 | 56.6 |
| Selector with a standard reranker (v1) | 56.6 | 58.6 |
| **Selector with a fine-tuned reranker (v2)** | **61.3** | **65.5** |

**How well the confidence gate works.** The cutoff was chosen on the training questions with a method
called *Learn-then-Test*. It comes with a guarantee: with 90% confidence, at most 10% of the answers it
marks as "confident" point to the wrong video.

| Questions | Marked confident | Right when confident |
|---|---:|---:|
| Train | 29.1% | 91.8% |
| Validation | 35.2% (51 of 145) | 92.2% |

**Rebuild these numbers yourself.** One command downloads the selection features from Hugging Face and
recomputes both tables and the ablations, then checks every number against this README. It takes about a
minute on a laptop and needs no GPU:

```bash
uv sync --frozen --group research
uv run --group research python -m development.evaluation.reproduce_tables
```

---

## Settings

You turn features on and off with environment variables. Put them in front of the start command, as in
Step 5, or add them to `backend/.env`.

| Setting | Default | What it does |
|---|---|---|
| `MEDIX_SOURCE_SELECTOR` | `off` | `on` uses the learned video picker (v2). Needs the reranker in `data/models/` |
| `MEDIX_CONFIDENCE_GATE` | `off` | `on` turns on the confidence check (cutoff 0.9928). A number sets your own cutoff |
| `MEDIX_CONFIDENCE_GATE_MODE` | `warn` | `warn` answers with a caution. `abstain` holds back the clip when unsure |
| `MEDIX_SELECTION_RETRIEVAL_WEIGHT` | `0.8` | How much the simple rule trusts search over the moment score |
| `MEDIX_CLIP_RERANK` | `off` | Extra image check with CLIP (slower). Keep it `off` when the selector is on |
| `MEDIX_SAFETY_POLICY` | `v2` | `v1` brings back the older, stricter safety rules |
| `MEDIX_VISION_PROVIDER` | `voyager` | `disabled` turns off image questions |

To see which settings are active, open **http://localhost:5001/api/health** and look under
`canonical_pipeline.effective`.

<details>
<summary><b>All API routes</b></summary>

| Route | What it does |
|---|---|
| `GET /api/health` | Shows whether everything loaded, and the active settings |
| `GET /api/ready` | Returns an error (503) until the models have finished loading |
| `POST /api/query` | Answers a text question |
| `POST /api/multimodal/query` | Answers a question with a photo attached |
| `POST /api/tts` | Reads text aloud and returns a WAV file |
| `GET /api/artifacts/{path}` | Serves the generated video clips |

</details>

---

## Reproducing the Experiments

The quickest check is the one-command rebuild in [Results](#results). It starts from the released files on
Hugging Face:

| Release | What it holds |
|---|---|
| [`sairithwik/medix-reranker-minilm-medvidqa`](https://huggingface.co/sairithwik/medix-reranker-minilm-medvidqa) | The fine-tuned reranker used by the video picker |
| [`sairithwik/medix-selection-features`](https://huggingface.co/datasets/sairithwik/medix-selection-features) | Every train and validation question's top 30 candidate videos, with all scores |

To redo the experiments from scratch, use the scripts in `development/evaluation/`. The heavy steps ran on
ASU's **Sol** supercomputer, using the `.sbatch` job files in that folder.

Every script explains its options when you add `--help`, for example:

```bash
uv run --no-sync python development/evaluation/gate_guarantee.py --help
```

| Order | What it does | Script in `development/evaluation/` |
|---|---|---|
| 1 | Scores every candidate video for every question | `measure_selection.py` |
| 2 | Fine-tunes the reranker on the training questions | `finetune_reranker.py` |
| 3 | Trains and compares the selectors | `learn_selector.py` |
| 4 | Runs the BM25 keyword-search baseline | `bm25_baseline.py` |
| 5 | Removes one part at a time to see what matters | `selector_ablations.py` |
| 6 | Picks the confidence cutoff and checks its guarantee | `gate_guarantee.py` |
| 7 | Tests whether differences are statistically significant | `paired_stats.py` |
| 8 | Rebuilds every results table from the released features | `reproduce_tables.py` |

---

## Project Structure

```text
Medix/
├── backend/                     The Python server (FastAPI)
│   ├── api/                       web routes, request checks, login tokens
│   ├── services/                  runs the steps in order, safety check (step 1)
│   ├── video_retrieval/           video search (step 2)
│   ├── temporal_localization/     finding the best moment (step 3)
│   ├── selection/                 video picker and confidence gate (steps 4-5)
│   ├── generation/                writing and checking the answer (step 6)
│   ├── evidence/                  collecting the evidence for an answer
│   ├── video_processing/          cutting clips with FFmpeg
│   └── adapters/                  connections to models, transcripts and speech
├── frontend/                    The chat website (Next.js)
├── data/                        Video list and the files you build in Step 4
├── MedVidQA/                    The question dataset (train / val / test)
├── development/                 Everything for research, not needed to run Medix
│   ├── evaluation/                experiments and their results
│   ├── figures/                   diagrams and the scripts that draw them
│   ├── scripts/                   tools to clean the dataset and download videos
│   ├── tests/                     backend tests
│   └── docs/                      architecture and deployment guides
├── Dockerfile                   Builds the backend as a container
├── vercel.json                  Deploys backend and website together on Vercel
└── pyproject.toml               Python packages and tool settings
```

---

## FAQ

<details>
<summary><b>Why did Medix not answer my question?</b></summary>

Look at `abstention_reason` in the reply. The common reasons are:

- The chosen video's transcript or file is not downloaded yet (see Quick Start, Step 4).
- No line in the transcript supports an answer.
- The confidence gate is in `abstain` mode and Medix was unsure.
- The safety check restricted the question.

</details>

<details>
<summary><b>Can I run Medix without a Voyager key?</b></summary>

Not for written answers, because the language model runs on Voyager.

For testing, you can set `answer_model: "extractive"` in `backend/config.yaml`. Medix will then quote
the most relevant transcript lines directly, without a language model.

</details>

<details>
<summary><b>How do I run the same checks as the automated tests (CI)?</b></summary>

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

</details>

<details>
<summary><b>Is the chat reply checked by a doctor?</b></summary>

No. The checks are automatic: every claim must be supported by the video transcript or by one of the
short NHS and St John Ambulance guides (bandages, cuts and bleeding, injury warning signs, burns). This
is not a clinical review.

</details>

<details>
<summary><b>How do I run the backend on the Sol supercomputer?</b></summary>

1. Submit the job: `sbatch backend/medix_live_backend.sbatch`
2. Connect the compute node to a port on your computer (for example 5002) with an SSH tunnel.
3. In `frontend/.env.local`, set `MEDIX_API_URL=http://127.0.0.1:5002` and restart the website.

</details>

<details>
<summary><b>How do I put Medix online?</b></summary>

Vercel can run the backend container (from `Dockerfile`) and the website together, using `vercel.json`.
Render is also supported. The full guide is in
[development/docs/DEPLOYMENT.md](development/docs/DEPLOYMENT.md).

</details>

---

## Citation

If Medix helps your work, please cite this repository. GitHub's **Cite this repository** button (from
`CITATION.cff`) gives the same entry:

```bibtex
@software{medix2026,
  title  = {Medix: Evidence-Grounded Answers from Medical How-To Videos},
  author = {Kukunuri, Sai Rithwik},
  year   = {2026},
  url    = {https://github.com/YB-Yottabyte/Medix}
}
```

## Acknowledgements

Medix builds on:

- the [MedVidQA](https://github.com/deepaknlp/MedVidQACL) dataset and the TREC 2024 MedVidQA judgments
- the [Vercel Chatbot](https://github.com/vercel/chatbot) template for the website (Apache 2.0, see
  `frontend/LICENSE`)
- [Sentence-Transformers](https://www.sbert.net/) models for search and reranking
- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) for speech
- ASU Research Computing's Sol and Voyager services

Each keeps its own license.

## License

Released under the [Apache 2.0 License](LICENSE).
