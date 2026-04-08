import json
import logging
import subprocess
from pathlib import Path

from datasets import load_dataset

logger = logging.getLogger(__name__)

# Repo-specific install commands (run after git checkout, before agent starts)
REPO_INSTALL_COMMANDS = {
    "django/django": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "sympy/sympy": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "scikit-learn/scikit-learn": ["pip", "install", "-e", ".", "-q", "--no-build-isolation", "--break-system-packages"],
    "matplotlib/matplotlib": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "pytest-dev/pytest": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "sphinx-doc/sphinx": ["pip", "install", "-e", ".[test]", "-q", "--break-system-packages"],
    "pallets/flask": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "psf/requests": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "astropy/astropy": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "pylint-dev/pylint": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "pydata/xarray": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
    "mwaskom/seaborn": ["pip", "install", "-e", ".", "-q", "--break-system-packages"],
}


def load_instances(
    dataset_name: str,
    split: str = "test",
    instance_ids: list[str] | None = None,
) -> list[dict]:
    ds = load_dataset(dataset_name, split=split)
    instances = [dict(row) for row in ds]
    if instance_ids:
        id_set = set(instance_ids)
        instances = [inst for inst in instances if inst["instance_id"] in id_set]
    return instances


def setup_repo(instance: dict, workdir: str) -> str:
    repo = instance["repo"]
    base_commit = instance["base_commit"]
    repo_dir = Path(workdir) / "repos" / repo.replace("/", "__")

    if not repo_dir.exists():
        repo_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--quiet", f"https://github.com/{repo}.git", str(repo_dir)],
            check=True,
            timeout=600,
        )

    # Reset to base commit
    subprocess.run(["git", "checkout", "--force", base_commit], cwd=repo_dir, check=True, timeout=60,
                    capture_output=True)
    subprocess.run(["git", "clean", "-fdx", "--quiet"], cwd=repo_dir, check=True, timeout=60,
                    capture_output=True)

    # Install repo dependencies
    install_cmd = REPO_INSTALL_COMMANDS.get(repo)
    if install_cmd:
        logger.info(f"Installing {repo}...")
        result = subprocess.run(
            install_cmd, cwd=repo_dir, capture_output=True, text=True, timeout=300,
        )
        if result.returncode != 0:
            logger.warning(f"Install failed (non-fatal): {result.stderr[:200]}")
        else:
            logger.info(f"Install complete for {repo}")

    return str(repo_dir)


def extract_patch(repo_path: str) -> str:
    """Extract git diff, excluding test files."""
    result = subprocess.run(
        ["git", "diff", "HEAD", "--", ".", ":!tests/", ":!test/", ":!testing/"],
        cwd=repo_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout


def save_prediction(
    instance_id: str,
    patch: str,
    output_path: str,
    model_name: str,
):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "instance_id": instance_id,
        "model_patch": patch,
        "model_name_or_path": model_name,
    }
    with open(output_path, "a") as f:
        f.write(json.dumps(entry) + "\n")
