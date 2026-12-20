"""user-facing command documentation stays aligned with argparse."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from mores import cli


def test_readme_covers_every_top_level_command(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--help"])
    assert stopped.value.code == 0
    help_text = capsys.readouterr().out
    choices = re.search(r"\{([^}]+)\}", help_text)
    assert choices, "argparse help did not expose the top-level command list"

    commands = set(choices.group(1).split(","))
    readme = Path("readme.md").read_text()
    missing = sorted(command for command in commands if f"mores {command}" not in readme)

    assert not missing, f"top-level commands missing from readme.md: {missing}"


def test_readme_covers_export_vault_flags_and_generated_ownership(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["export-vault", "--help"])
    assert stopped.value.code == 0
    help_text = capsys.readouterr().out
    flags = set(re.findall(r"--[a-z][a-z-]+", help_text)) - {"--help"}
    readme = Path("readme.md").read_text()

    missing = sorted(flag for flag in flags if flag not in readme)
    assert not missing, f"export-vault flags missing from readme.md: {missing}"
    for contract in (
        "owner: generator",
        "worlds/<slug>/generated/<run-id>/",
        "worlds/<slug>/canon/",
        "manifest.json",
    ):
        assert contract in readme, f"generated-world contract missing: {contract}"


def test_flavor_docs_never_instruct_mores_to_operate_shared_model_infrastructure():
    plan = " ".join(Path("readme.md").read_text().lower().split())

    assert "lms server start" not in plan
    assert "lms load" not in plan
    assert "shared infrastructure" in plan
    assert "does not start, stop, load, or unload" in plan


def test_kept_world_examples_respect_retention_and_override_policy():
    readme = Path("readme.md").read_text()
    history_example = readme.split("with history", 1)[1].split("```", 2)[1]
    assert "mores run --years 1000 --log --keep" in history_example

    assert "--provider" not in history_example
    assert "--model" not in history_example


def test_source_archive_excludes_local_state_without_git_metadata(tmp_path):
    import shutil
    import subprocess
    import tarfile

    project = tmp_path / "source"
    project.mkdir()
    for name in ("pyproject.toml", "readme.md", "LICENSE", ".gitignore"):
        shutil.copy2(name, project / name)
    included = ("mores/__init__.py", "config/mores.toml", ".env.example")
    private = (".env", "config/worlds/private.toml", "docs/plans/private.md",
               "backups/private.txt", "reports/private.json", "worlds/private.json",
               "mores/.env", "scripts/.secrets/credential.txt", "mores/__pycache__/local.pyc")
    for name in (*included, *private):
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic fixture\n")
    subprocess.run(["uv", "build", "--offline", "--no-build-isolation", "--sdist", "--out-dir", str(tmp_path / "dist")],
                   cwd=project, check=True, capture_output=True, text=True, timeout=60)
    archive = next((tmp_path / "dist").glob("*.tar.gz"))
    with tarfile.open(archive) as source:
        names = {str(Path(*Path(member.name).parts[1:])) for member in source.getmembers()}
    assert set(included) <= names
    assert not set(private) & names
