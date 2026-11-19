"""CLI smoke tests (offline)."""

from __future__ import annotations

from typing import Any

import pytest

import cli
from tests.conftest import FAKE_PDF, GOLDEN_CSV, FakeReader


def test_text_only_prints_pdf_text(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = cli.main([str(FAKE_PDF), "--type", "distributors", "--text-only"])
    assert exit_code == cli.EXIT_OK
    assert "FAKE CHOC BAR 50G (24)" in capsys.readouterr().out


def test_unknown_type_is_rejected() -> None:
    with pytest.raises(SystemExit):
        cli.main([str(FAKE_PDF), "--type", "mystery"])


def test_missing_api_key_gives_clear_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert cli.main([str(FAKE_PDF), "--type", "distributors"]) == cli.EXIT_PROBLEM
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().out


def test_full_run_with_fake_reader(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    distributors_answer: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(cli, "DeepSeekClient", lambda settings: FakeReader(distributors_answer))
    exit_code = cli.main([str(FAKE_PDF), "--type", "distributors", "-o", str(tmp_path)])

    output = capsys.readouterr().out
    assert exit_code == cli.EXIT_OK
    assert "[PASS] Totals match invoice" in output
    assert (tmp_path / "9900123.csv").read_bytes() == GOLDEN_CSV.read_bytes()
