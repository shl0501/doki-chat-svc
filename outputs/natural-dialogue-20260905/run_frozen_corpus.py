"""Run the existing bounded harness against an explicitly frozen external corpus."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import evaluate_natural_dialogue as ev

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--corpus", type=Path, required=True)
args, remaining = parser.parse_known_args()
ev.DEFAULT_CORPUS_PATH = args.corpus.resolve()
sys.argv = [sys.argv[0], *remaining]
raise SystemExit(ev.main())
