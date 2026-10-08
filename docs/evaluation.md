# Evaluating a classifier through the platform

```bash
docker compose --profile ml up -d --build --wait
python3 scripts/evaluate.py --model deterministic --output artifacts/evaluation-deterministic.json
python3 scripts/evaluate.py --model minilm --output artifacts/evaluation-minilm.json
```

The runner submits every case through the API, waits for a terminal result, and reports job success, classification accuracy, abstentions, attempt counts and model-call latency. It records the source commit and whether the worktree was dirty. Preserve this distinction when comparing results.

`datasets/support-fixture.json` is an 18-case handwritten synthetic fixture with three support categories and three out-of-domain examples. It demonstrates the complete evaluation path and exercises abstention. It is not a representative customer dataset and should not be used to claim general model accuracy. Label descriptions and the MiniLM threshold are fixed in code; a production evaluation should separate calibration and held-out datasets, examine class balance, audit ambiguous examples and define the cost of false acceptance versus abstention.

During initial development all 18 jobs succeeded with both engines. The fixture engine selected the expected answer on 12/18 cases; MiniLM selected the expected answer on 18/18, including the three expected abstentions. These are fixture observations from a dirty worktree, not release benchmarks. Published release results should record the exact clean source version and environment.

Model latency measures the model function and its tokenization/pooling. Evaluation wall time includes submission, queueing, polling and execution. Neither metric alone establishes control-plane scalability or distributed GPU throughput.
