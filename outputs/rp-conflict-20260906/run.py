"Use the serving evaluation harness with the frozen conflict corpus."

from pathlib import Path

from scripts import evaluate_natural_dialogue as evaluation

evaluation.DEFAULT_CORPUS_PATH = (
    Path(__file__).resolve().parents[2] / "data/evaluation/rp-conflict-v1/cases.json"
)
raise SystemExit(evaluation.main())
