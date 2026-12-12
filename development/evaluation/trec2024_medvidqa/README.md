# TREC 2024 MedVidQA: video retrieval judgments

Used by `development/evaluation/trec_medvidqa.py` to check Medix on questions that can have
more than one right video.

| File | What it is | Source |
|---|---|---|
| `trec-vcval-judgement.json` | 52 questions (Q1-Q52) → judged YouTube video ids, graded 2 = definitely relevant, 1 = possibly relevant, 0 = not relevant | https://trec.nist.gov/data/medvidqa/trec-vcval-judgement.json |
| `trec-vcval-judgement-segments.json` | Relevant videos with answer timestamps (50 questions; Q1 and Q10 have none) | https://trec.nist.gov/data/medvidqa/trec-vcval-judgement-segments.json |
| `test_questions.json` | Question text for Q1-Q52, copied from Table 1 of the track overview | https://arxiv.org/abs/2412.11056 |

Data page: https://trec.nist.gov/data/medvidqa2024.html (released January 2025, downloaded 2026-12-07).

Facts checked on download:
- about 52 judged videos per question (41-63); definitely relevant per question: median 6, mean 9 (0-30)
- 44 of 52 questions have two or more definitely relevant videos; 2 have no relevant video
- 1,711 unique judged videos; 348 are in Medix's 852-video MedVidQA library
- 139 relevant videos are MedVidQA train videos (the reranker was fine-tuned on other questions about them)

Cite: Gupta and Demner-Fushman, "Overview of TREC 2024 Medical Video Question Answering (MedVidQA) Track", arXiv:2412.11056.
