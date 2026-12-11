"""Paper-ledger commands against a temporary pretend-money account."""
import argparse
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAPER_PATH = ROOT / "polymarket-mcp" / "paper_ledger" / "paper.py"


def load_paper(tmp_path, monkeypatch):
    monkeypatch.setenv("PM_PAPER_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location(f"paper_ledger_{tmp_path.name}", PAPER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def paper(tmp_path, monkeypatch):
    return load_paper(tmp_path, monkeypatch)


def _init(paper, cash=100.0):
    paper.cmd_init(argparse.Namespace(cash=cash))


def _open(paper, stake=10.0, price=0.5, side="yes"):
    paper.cmd_open(
        argparse.Namespace(
            market="EXAMPLE: fictional Northwind bell",
            side=side,
            price=price,
            stake=stake,
            checklist="example only",
        )
    )


def test_win_pays_pretend_shares(paper):
    _init(paper)
    _open(paper, stake=10.0, price=0.5, side="yes")
    paper.cmd_settle(argparse.Namespace(id="PM-001", outcome="yes"))
    acct = paper.load_account()
    assert acct["real_orders"] is False
    assert acct["cash"] == 110.0
    last = paper.read_ledger()[-1]
    assert last["won"] is True
    assert last["pnl"] == 10.0
    assert paper.open_positions(paper.read_ledger()) == {}


def test_loss_keeps_the_stake(paper):
    _init(paper)
    _open(paper, stake=10.0, price=0.25, side="yes")
    paper.cmd_settle(argparse.Namespace(id="PM-001", outcome="no"))
    assert paper.load_account()["cash"] == 90.0
    assert paper.read_ledger()[-1]["pnl"] == -10.0


def test_ids_increment_and_status_runs(paper, capsys):
    _init(paper)
    _open(paper, stake=5.0, price=0.4)
    _open(paper, stake=5.0, price=0.4)
    ids = [row["id"] for row in paper.read_ledger() if row["event"] == "open"]
    assert ids == ["PM-001", "PM-002"]
    paper.cmd_status(argparse.Namespace())
    out = capsys.readouterr().out
    assert "Open paper positions: 2" in out
    assert "Pretend cash: $90.00" in out


def test_rejects_bad_price_overspend_and_double_init(paper):
    _init(paper)
    with pytest.raises(SystemExit):
        _open(paper, price=1.0)
    with pytest.raises(SystemExit):
        _open(paper, price=0.0)
    with pytest.raises(SystemExit):
        _open(paper, stake=1000.0, price=0.5)
    with pytest.raises(SystemExit):
        _init(paper)
    with pytest.raises(SystemExit):
        paper.cmd_settle(argparse.Namespace(id="PM-999", outcome="yes"))
