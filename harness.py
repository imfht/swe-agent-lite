import json
import logging
import subprocess
import threading
from pathlib import Path

from datasets import load_dataset

logger = logging.getLogger(__name__)

# Lock per repo to prevent concurrent clone
_clone_locks: dict[str, threading.Lock] = {}
_clone_locks_lock = threading.Lock()

# Lock for file writes
_write_lock = threading.Lock()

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


def _get_clone_lock(repo: str) -> threading.Lock:
    with _clone_locks_lock:
        if repo not in _clone_locks:
            _clone_locks[repo] = threading.Lock()
        return _clone_locks[repo]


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


def _ensure_clone(repo: str, workdir: str) -> Path:
    """Clone repo if not already cloned. Thread-safe."""
    repo_dir = Path(workdir) / "repos" / repo.replace("/", "__")
    lock = _get_clone_lock(repo)
    with lock:
        if not repo_dir.exists():
            repo_dir.parent.mkdir(parents=True, exist_ok=True)
            logger.info(f"Cloning {repo}...")
            subprocess.run(
                ["git", "clone", "--quiet", f"https://github.com/{repo}.git", str(repo_dir)],
                check=True, timeout=600,
            )
            logger.info(f"Cloned {repo}")
    return repo_dir


def setup_repo(instance: dict, workdir: str) -> str:
    """Set up a per-instance worktree for parallel-safe execution."""
    repo = instance["repo"]
    base_commit = instance["base_commit"]
    instance_id = instance["instance_id"]

    # Ensure base repo is cloned
    base_dir = _ensure_clone(repo, workdir)

    # Create a worktree for this instance
    wt_dir = Path(workdir) / "worktrees" / instance_id
    if wt_dir.exists():
        # Clean up stale worktree
        subprocess.run(["git", "worktree", "remove", "--force", str(wt_dir)],
                       cwd=base_dir, capture_output=True, timeout=60)
        import shutil
        if wt_dir.exists():
            shutil.rmtree(wt_dir)

    wt_dir.parent.mkdir(parents=True, exist_ok=True)

    lock = _get_clone_lock(repo)
    with lock:
        subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt_dir), base_commit],
            cwd=base_dir, check=True, capture_output=True, timeout=120,
        )

    # Clean the worktree
    subprocess.run(["git", "clean", "-fdx", "--quiet"], cwd=wt_dir, check=True,
                    capture_output=True, timeout=60)

    return str(wt_dir)


def cleanup_worktree(instance: dict, workdir: str):
    """Remove worktree after use to save disk."""
    repo = instance["repo"]
    instance_id = instance["instance_id"]
    base_dir = Path(workdir) / "repos" / repo.replace("/", "__")
    wt_dir = Path(workdir) / "worktrees" / instance_id

    if wt_dir.exists():
        import shutil
        shutil.rmtree(wt_dir, ignore_errors=True)
    # Prune worktree references
    subprocess.run(["git", "worktree", "prune"], cwd=base_dir,
                   capture_output=True, timeout=30)


def extract_patch(repo_path: str) -> str:
    """Extract git diff, excluding test files."""
    result = subprocess.run(
        ["git", "diff", "HEAD", "--", ".", ":!tests/", ":!test/", ":!testing/"],
        cwd=repo_path, capture_output=True, text=True, timeout=30,
    )
    return result.stdout


def save_prediction(instance_id: str, patch: str, output_path: str, model_name: str):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "instance_id": instance_id,
        "model_patch": patch,
        "model_name_or_path": model_name,
    }
    with _write_lock:
        with open(output_path, "a") as f:
            f.write(json.dumps(entry) + "\n")
