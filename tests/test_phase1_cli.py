"""End-to-end CLI wrappers, help, diagnostics and JSON."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from keep import lib
from keep.cli import app
from keep.core.skill import CAPABILITIES
from keep.schemas import DoctorCheck, DoctorReport

pytestmark = pytest.mark.usefixtures("hermetic")
runner = CliRunner()
PHASE1 = ["init", "storage", "doctor", "save", "search", "list", "get", "index"]


@pytest.mark.parametrize("command", PHASE1)
@pytest.mark.parametrize("flag", ["-h", "--help", "-V", "--version"])
def test_each_command_help_and_version(command: str, flag: str) -> None:
    result = runner.invoke(app, [command, flag])
    assert result.exit_code == 0, result.output
    if flag in ("-V", "--version"):
        assert result.stdout == f"keep {lib.version()}\n"
    if flag == "--help":
        assert result.stdout.strip() == lib.skill(command)


@pytest.mark.parametrize("command", ["init", "storage", "search", "list", "index"])
def test_structured_json_and_readable_default(command: str) -> None:
    lib.init_library()
    structured = runner.invoke(app, [command, "--json"])
    assert structured.exit_code == 0, structured.output
    assert isinstance(json.loads(structured.stdout), dict)
    readable = runner.invoke(app, [command])
    assert readable.exit_code == 0
    assert not readable.stdout.startswith("{")


def test_save_get_json_partial_enrich_and_bounded_cli(tmp_path: Path) -> None:
    lib.init_library()
    path = tmp_path / "source.md"
    path.write_text("# CLI source\n\nOptics reference.")
    saved = runner.invoke(
        app, ["save", "--from-file", str(path), "--source", "https://example.test/post", "--enrich", "--json"]
    )
    assert saved.exit_code == 0, saved.output
    data = json.loads(saved.stdout)
    assert data["saved"] is True
    assert data["enriched"] is False
    assert data["enrichment_skipped_reason"]
    assert "keep enrich" in saved.stderr
    assert "OPENAI_API_KEY" in saved.stderr
    read = runner.invoke(app, ["get", data["item_id"], "--offset", "2", "--limit", "5", "--json"])
    assert read.exit_code == 0, read.output
    assert len(json.loads(read.stdout)["content"]) == 5
    rebuild = runner.invoke(app, ["index", "--rebuild", "--json"])
    assert json.loads(rebuild.stdout)["mode"] == "rebuild"


@pytest.mark.parametrize("command", ["search", "list", "index", "get", "save"])
def test_uninitialized_cli_fails_on_stderr(command: str) -> None:
    arguments = [command, "missing"] if command == "get" else [command]
    result = runner.invoke(app, arguments)
    assert result.exit_code == 1, result.output
    assert result.stdout == ""
    assert "network/NAS" in result.stderr


def test_doctor_json_is_report_and_required_failure_exits_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    async def report(library: object) -> DoctorReport:
        return DoctorReport(
            ok=False, checks=[DoctorCheck(name="library", ok=False, required=True, detail="Fixture unavailable")]
        )

    monkeypatch.setattr(lib, "run_doctor", report)
    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["checks"][0]["required"]


async def test_doctor_checks_dependencies_without_model_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    import amplifier_agent

    async def providers() -> list:
        return [SimpleNamespace(provider="openai", credentials="found")]

    monkeypatch.setattr(amplifier_agent, "list_providers", providers)
    lib.init_library()
    report = await lib.run_doctor()
    assert report.ok
    assert next(check for check in report.checks if check.name == "amplifier-agent").ok
    assert {check.name for check in report.checks} >= {
        "library",
        "storage-auth",
        "yt-dlp",
        "ffmpeg",
        "playwright",
        "browser-bridge",
        "YOUTUBE_API_KEY",
        "amplifier-agent",
    }


def test_noninteractive_storage_auth_is_loud() -> None:
    result = runner.invoke(app, ["storage", "auth", "--library", "smb://host/share"])
    assert result.exit_code == 1
    assert "KEEP_STORAGE_PASSWORD" in result.stderr


def test_registry_has_all_phase1_commands() -> None:
    assert set(PHASE1).issubset({cap.name for cap in CAPABILITIES})
