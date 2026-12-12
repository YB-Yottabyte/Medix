# Development support

The application lives in `frontend/` (website and chat) and `backend/` (API and evidence
pipeline). This folder holds everything that supports research and maintenance but is not
needed to run Medix.

| Folder | Contents |
| --- | --- |
| `evaluation/` | Experiments, Sol job scripts, frozen results and paper figure builders |
| `figures/` | Pipeline and teaser figures (SVG sources and the scripts that build them) |
| `scripts/` | Dataset cleaning, resource recovery, catalog and collection builders |
| `tests/` | Backend regression tests (run in CI) |
| `docs/` | Architecture, deployment and research notes |

Run tools from the repository root:

```bash
uv run --env-file backend/.env --no-sync python -m backend.app
uv run --no-sync python -m development.scripts.build_runtime_collection --help
sbatch backend/medix_live_backend.sbatch   # live backend on Sol
```

Runtime resources are in the root `data/` folder and the source dataset is in `MedVidQA/`.
Generated evaluation outputs stay local and can be rebuilt from the documented runners.
Deployment instructions are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
