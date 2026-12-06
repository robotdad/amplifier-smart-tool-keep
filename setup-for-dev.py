"""
Cross-platform script to set up a development environment for the project.
It assumes that you have installed all the prerequisites listed in CONTRIBUTING.md.
"""

from pathlib import Path
import shlex
import subprocess

REFERENCE_ROOT = Path(__file__).parent / "reference"
REFERENCES = [
    "https://github.com/microsoft/amplifier-smart-tools",
    "https://github.com/microsoft/amplifier-agent",
    "https://github.com/agentskills/agentskills",
]


def run(command: str) -> None:
    """Run a command, forwarding its output to this process's stdout and stderr."""
    subprocess.run(shlex.split(command), check=True)


def clone_or_update_references() -> None:
    """Clone every reference repository that is absent, and move each present one to its branch's latest commit."""
    for repository in REFERENCES:
        destination = REFERENCE_ROOT / repository.rsplit("/", 1)[-1]
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "clone", "--depth", "1", "--single-branch", repository, str(destination)], check=True
            )
            continue
        subprocess.run(["git", "-C", str(destination), "fetch", "--depth", "1"], check=True)
        # A shallow fetch leaves nothing to fast-forward from, so the clone is moved instead. `--keep` keeps any
        # local edits, and stops rather than overwrite one.
        subprocess.run(["git", "-C", str(destination), "reset", "--keep", "FETCH_HEAD"], check=True)


def main() -> None:
    run("uv --version")
    run("prek --version")
    run("uv sync --frozen --all-extras --all-groups")
    run("prek install")
    clone_or_update_references()


if __name__ == "__main__":
    main()
