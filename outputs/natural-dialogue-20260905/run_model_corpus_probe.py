"""Compare a model on real generated chains using a temporary content snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import evaluate_natural_dialogue as ev

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--corpus", type=Path, required=True)
parser.add_argument("--model", choices=("gemini-3.6-flash",), required=True)
parser.add_argument("--source-data-dir", type=Path, required=True)
parser.add_argument("--output-dir", type=Path, required=True)
args, remaining = parser.parse_known_args()
if args.output_dir.exists():
    raise SystemExit("Refusing existing probe evidence directory")
source = args.source_data_dir.resolve()
config = json.loads(
    (source / "models/dialogue-gemini-3-8-flash-native-medium-v1.json").read_text()
)
prior_revision = config["configVersion"]
config.update(configVersion="experiment-gemini-3-6-flash-native-medium-v1", model=args.model)
ev.DEFAULT_CORPUS_PATH = args.corpus.resolve()
with tempfile.TemporaryDirectory(prefix="rqc-model-probe-") as directory:
    data = Path(directory) / "data"
    shutil.copytree(source, data)
    (data / "models" / f"{config['configVersion']}.json").write_text(
        json.dumps(config, indent=2) + "\n"
    )
    changed = []
    for path in sorted((data / "split_prompt_bundles").glob("*.json")):
        value = json.loads(path.read_text())
        if value.get("dialogue", {}).get("modelConfigRevision") == prior_revision:
            value["dialogue"]["modelConfigRevision"] = config["configVersion"]
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            changed.append(str(path.relative_to(data)))
    assert len(changed) == 20, changed
    args.output_dir.mkdir(parents=True)
    (args.output_dir / "probe-provenance.json").write_text(
        json.dumps(
            {
                "classification": "development-discovery-after-heldout-review",
                "sourceDataDir": str(source),
                "sourceModelRevision": prior_revision,
                "modelConfig": config,
                "changedTemporaryBundleReferences": changed,
                "corpusSha256": hashlib.sha256(args.corpus.read_bytes()).hexdigest(),
                "method": "Temporary full data copy; only dialogue model references/config differ. "
                "Actual generated continuations recompile with this arm's outputs.",
            },
            indent=2,
        ) + "\n"
    )
    status = ev.main(
        ["--data-dir", str(data), "--output-dir", str(args.output_dir), *remaining]
    )
raise SystemExit(status)
