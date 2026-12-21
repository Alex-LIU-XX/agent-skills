#!/usr/bin/env python3
"""Self-test the aliyun-dlc-training workflow with a temporary git repo.

It uses a tiny fake ``swanlab`` package so the check is self-contained; the
real SwanLab 0.9.2 API was also verified during development.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

from planlib import build_job_request, load_plan, verify_approval  # noqa: E402
from yaml_subset import YamlSubsetError, loads_yaml  # noqa: E402


def _run(args, env=None, cwd=None, expect=0):
    proc = subprocess.run(
        [str(arg) for arg in args],
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
    )
    if expect is not None and proc.returncode != expect:
        raise AssertionError(
            f"command returned {proc.returncode}, expected {expect}: {args}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    return proc


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _fixture(root: Path):
    repo = root / "repo"
    storage = root / "storage"
    for name in ("checkpoints", "datasets", "smoke", "runs"):
        (storage / name).mkdir(parents=True, exist_ok=True)
    _write(
        repo / "docs" / "storage.md",
        f"""# Storage

```storage-config
root={storage}
tiers=checkpoints,datasets,smoke,runs
extras=
forbidden_prefixes=
check_depth=2
check_broken_symlinks=no
ignore=
weights_tiers=checkpoints
datasets_tiers=datasets
```
""",
    )
    _write(
        repo / "configs" / "model_train.yaml",
        """model:
  pretrained_path: /mnt/models/demo/pretrained
dataset:
  root: /mnt/datasets/demo
train:
  batch_size: 8
  max_steps: 10
output:
  run_root: /mnt/runs
""",
    )
    _write(
        repo / "scripts" / "train.sh",
        """#!/usr/bin/env bash
set -euo pipefail
CONFIG_YAML="${1:-}"
[ -f "$CONFIG_YAML" ] || { echo "missing config" >&2; exit 1; }
if [ "${DRY_RUN:-0}" = "1" ]; then echo "DRY_RUN: python train.py --config $CONFIG_YAML"; exit 0; fi
python train.py --config "$CONFIG_YAML"
""",
    )
    _write(
        repo / "scripts" / "effective.yaml",
        """model:
  pretrained_path: /mnt/models/demo/pretrained
train:
  batch_size: 8
""",
    )
    _write(
        repo / "src" / "logger.py",
        """import os
import swanlab

def init_tracker(cfg):
    swanlab.login(api_key=os.environ.get("SWANLAB_API_KEY"), save=True)
    swanlab.init(project=cfg["project"], name=cfg["name"], log_dir=cfg["log_dir"], mode="online")
    return swanlab

def log_metric(metrics, step):
    swanlab.log(metrics, step=step)

def finish():
    swanlab.finish()
""",
    )

    # A tiny fake swanlab package for the static signature + disabled probe.
    fake = root / "fake-py" / "swanlab"
    _write(
        fake / "__init__.py",
        '''"""Fake SwanLab for aliyun-dlc-training self-test."""
__version__ = "0.9.2-selftest"


def login(api_key=None, relogin=False, host=None, save=False, timeout=10):
    return True


def init(*, project=None, name=None, log_dir=None, mode=None, workspace=None, **kwargs):
    if mode == "disabled":
        return object()
    return object()


def log(data, step=None):
    return None


def finish(state="success", error=None, async_log_timeout=None):
    return None


def get_run():
    return None


class Api:
    def __init__(self, api_key=None, host=None):
        self.api_key = api_key
        self.host = host
''',
    )

    for args in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "selftest@example.com"],
        ["git", "config", "user.name", "selftest"],
        ["git", "add", "."],
        ["git", "commit", "-qm", "fixture"],
    ):
        _run(args, cwd=repo)
    return repo, storage


def test_yaml_subset():
    doc = loads_yaml(
        """---
a: "x: y # not comment"
b: 'it''s'
c:
  - name: one
    value: 1
  - name: two
    value: 2
d: |
  line 1
  line 2
e: {x: 1, y: "z"}
...
"""
    )
    assert doc["a"] == "x: y # not comment"
    assert doc["b"] == "it's"
    assert [item["name"] for item in doc["c"]] == ["one", "two"]
    assert doc["d"] == "line 1\nline 2\n"
    assert doc["e"] == {"x": 1, "y": "z"}
    for bad in ("a: &x 1\nb: *x\n", "a:\n\tb: 1\n", "a: 1\n---\nb: 2\n"):
        try:
            loads_yaml(bad)
        except YamlSubsetError:
            pass
        else:
            raise AssertionError(f"expected YamlSubsetError for {bad!r}")


def main() -> int:
    test_yaml_subset()
    with tempfile.TemporaryDirectory(prefix="dlc-training-selftest-") as tmp:
        root = Path(tmp).resolve()
        repo, storage = _fixture(root)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "fake-py") + os.pathsep + env.get("PYTHONPATH", "")

        _run(
            [
                sys.executable,
                SCRIPTS / "check_swanlab_api.py",
                "--repo",
                repo,
                "--python",
                sys.executable,
                "--file",
                "src/logger.py",
                "--out",
                "docs/dlc/swanlab-api-check.json",
            ],
            env=env,
            cwd=repo,
        )

        _run(
            [
                sys.executable,
                SCRIPTS / "record_train_infra_review.py",
                "--repo",
                repo,
                "--config",
                "configs/model_train.yaml",
                "--launcher",
                "scripts/train.sh",
                "--effective-config",
                "scripts/effective.yaml",
                "--model-weights-path",
                "/mnt/models/demo/pretrained",
                "--dataset-path",
                "/mnt/datasets/demo",
                "--run-root",
                "/mnt/runs/demo_run",
                "--final-report-hook",
                "scripts/train.sh",
                "--open-loop-command",
                "python eval.py --config scripts/effective.yaml",
                "--reviewed-by",
                "selftest",
                "--confirm-train-infra-reviewed",
            ],
            cwd=repo,
        )
        review = json.loads((repo / "docs/dlc/train-infra-review.json").read_text())
        assert review["repo"]["dirty"] is False, "evidence artifacts must not make repo dirty"

        plan = repo / "docs/dlc/plans/demo_run.yaml"
        _run(
            [
                sys.executable,
                SCRIPTS / "new_plan.py",
                "--repo",
                repo,
                "--run-id",
                "demo_run",
                "--training-config",
                "configs/model_train.yaml",
                "--launcher",
                "scripts/train.sh",
                "--logger-file",
                "src/logger.py",
                "--swanlab-project",
                "demo_project",
                "--swanlab-mode",
                "online",
                "--out",
                plan,
            ],
            cwd=repo,
        )

        text = plan.read_text()
        replacements = {
            "<container-code-root>": "/mnt/code/repo",
            "<container-config>": "/mnt/code/repo/configs/model_train.yaml",
            "<container-command>": "bash /mnt/code/repo/scripts/train.sh /mnt/code/repo/configs/model_train.yaml",
            "<region>": "cn-beijing",
            "<endpoint>": "pai-dlc.cn-beijing.aliyuncs.com",
            "<resource-id>": "quota-test",
            "<image>": "registry.example.com/demo:latest",
            "<vpc-id>": "vpc-test",
            "<switch-id>": "vsw-test",
            "<security-group-id>": "sg-test",
            "<model-uri>": "bmcpfs://cpfs-test/models/",
            "<model-mount-path>": "/mnt/models/",
            "<dataset-uri>": "bmcpfs://cpfs-test/datasets/",
            "<dataset-mount-path>": "/mnt/datasets/",
            "<code-uri>": "bmcpfs://cpfs-test/code/",
            "<code-mount-path>": "/mnt/code/",
            "<runs-uri>": "bmcpfs://cpfs-test/runs/",
            "<runs-mount-path>": "/mnt/runs/",
        }
        for old, new in replacements.items():
            text = text.replace(old, new)
        plan.write_text(text)
        _run([sys.executable, SCRIPTS / "validate_plan.py", plan], cwd=repo)

        # Negative: model role missing.
        bad_role = repo / "docs/dlc/plans/bad-role.yaml"
        bad_role.write_text(
            text.replace(
                "    - name: model-weights\n      role: model",
                "    - name: model-weights\n      role: other",
            )
        )
        _run([sys.executable, SCRIPTS / "validate_plan.py", bad_role], cwd=repo, expect=1)

        # Negative: secret accidentally put in dlc.env.
        bad_secret = repo / "docs/dlc/plans/bad-secret.yaml"
        bad_secret.write_text(
            text.replace(
                '  env:\n    SWANLAB_MODE: "online"',
                '  env:\n    SWANLAB_API_KEY: "not-allowed"\n    SWANLAB_MODE: "online"',
            )
        )
        _run([sys.executable, SCRIPTS / "validate_plan.py", bad_secret], cwd=repo, expect=1)

        # Negative: plan says local while the reviewed code passes mode="online".
        bad_mode = repo / "docs/dlc/plans/bad-mode.yaml"
        bad_mode.write_text(
            text.replace('SWANLAB_MODE: "online"', 'SWANLAB_MODE: "local"').replace(
                '    mode: "online"', '    mode: "local"'
            )
        )
        _run([sys.executable, SCRIPTS / "validate_plan.py", bad_mode], cwd=repo, expect=1)

        # Negative: a literal secret embedded in the container command.
        bad_cmd = repo / "docs/dlc/plans/bad-command-secret.yaml"
        bad_cmd.write_text(
            text.replace(
                "  command: |\n"
                "    bash /mnt/code/repo/scripts/train.sh /mnt/code/repo/configs/model_train.yaml\n",
                '  command: "export SWANLAB_API_KEY=literal-secret"\n',
            )
        )
        _run([sys.executable, SCRIPTS / "validate_plan.py", bad_cmd], cwd=repo, expect=1)

        _run(
            [
                sys.executable,
                SCRIPTS / "approve_plan.py",
                plan,
                "--approved-by",
                "selftest",
            ],
            cwd=repo,
            expect=2,
        )
        _run(
            [
                sys.executable,
                SCRIPTS / "approve_plan.py",
                plan,
                "--approved-by",
                "selftest",
                "--user-confirmed",
            ],
            cwd=repo,
        )
        approval, errors = verify_approval(plan)
        assert approval and not errors

        # A one-byte change invalidates the approval.
        original = plan.read_text()
        plan.write_text(original + "\n# changed after approval\n")
        approval, errors = verify_approval(plan)
        assert approval and errors, "modified plan must invalidate approval"
        plan.write_text(original)

        data = load_plan(plan)
        body = build_job_request(data)
        assert body["DataSources"][0]["MountAccess"] == "RO"
        assert body["CustomEnvs"][0]["Visible"] == "private"
        assert body["CustomEnvs"][0]["Value"] == "<redacted:SWANLAB_API_KEY>"

        dry_env = dict(env)
        dry_env["SWANLAB_API_KEY"] = "selftest-secret"
        proc = _run(
            [
                sys.executable,
                SCRIPTS / "submit_dlc.py",
                plan,
                "--dry-run",
            ],
            env=dry_env,
            cwd=repo,
        )
        assert "selftest-secret" not in proc.stdout
        assert "<redacted:SWANLAB_API_KEY>" in proc.stdout

        # Storage roots are not created by the skill; this proves the gate is live.
        shutil.rmtree(storage)
        _run([sys.executable, SCRIPTS / "validate_plan.py", plan], cwd=repo, expect=1)

    print("SELFTEST PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
