"""Execute the serving gate wrapper without launching external evaluation."""

import subprocess
from pathlib import Path

from tests.support.paths import REPO_ROOT

GATE_ALL = REPO_ROOT / "scripts/gate_all.sh"


def test_gate_all_only_runs_the_serving_deploy_gate(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "gate_all.sh").write_text(
        GATE_ALL.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (scripts / "gate_serving.sh").write_text(
        "#!/usr/bin/env bash\ntouch serving-ran\n",
        encoding="utf-8",
    )
    (scripts / "gate_evaluation.sh").write_text(
        "#!/usr/bin/env bash\ntouch evaluation-ran\nexit 97\n",
        encoding="utf-8",
    )
    (scripts / "gate_serving.sh").chmod(0o755)
    (scripts / "gate_evaluation.sh").chmod(0o755)

    result = subprocess.run(
        ["bash", scripts / "gate_all.sh"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "serving-ran").exists()
    assert not (tmp_path / "evaluation-ran").exists()
