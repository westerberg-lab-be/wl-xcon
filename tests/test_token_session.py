"""**The sample session with tokens** (`tools/token_session.py`; XC-955), what wl-xpreproc tests its
reading of a token session with: that it runs, is handed over whole by our own checks, holds every
kind of token change its head says it holds, and that the account written beside it, `expected.json`,
is the record's -- and that a record or an account that is wrong is found to disagree."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

import _pipeline
from _sessions import WALL
from wl_xcon import handoff

ROOT = Path(__file__).resolve().parents[1]


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _tool():
    spec = importlib.util.spec_from_file_location("token_session",
                                                  ROOT / "tools" / "token_session.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


@pytest.fixture(scope="module")
def _made(tmp_path_factory):
    """The tool, the folder it was given and the session's own, made once."""
    tool = _tool()
    out = tmp_path_factory.mktemp("tokens") / "sample"
    return tool, out, tool.session(out, start=WALL)


def test_the_token_session_is_whole_and_names_no_person_or_folder(_made):
    """Closed, with its manifest and its `DONE`, which lists every file there is; taken in whole by
    wl-xpreproc's own watcher, every file verified, as our handoff's own test asks of a real session; a
    demo by its `config.json`, its gaze scripted; and no file holds a folder of this computer, or a
    person."""
    _, out, folder = _made
    xcon = folder / "xcon"
    assert handoff.closed(folder) and (folder / "session_manifest.yaml").is_file()
    assert {entry.path for entry in _pipeline.marker(folder).files} == {
        path.name for path in xcon.iterdir()} - {"DONE"}
    pipeline = _pipeline.Pipeline(out)
    assert pipeline.scan() == {folder.name: "ingested"} and pipeline.quarantined == {}
    assert pipeline.landed[folder.name]["integrity"] == "verified"
    assert json.loads((xcon / "config.json").read_text())["demo"]["gaze"] == "scripted"
    for path in (*xcon.iterdir(), folder / "session_manifest.yaml", out / "expected.json"):
        text = path.read_text(encoding="utf-8")
        for private in (str(ROOT), str(out), str(Path.home()), Path.home().name):
            assert private not in text, (path, private)
    people = {json.dumps(row["by"]) for row in _rows(xcon / "controls.jsonl")}
    assert people == {"null", json.dumps({"kind": "box", "name": "demo"})}


def test_the_record_holds_every_kind_of_token_change_the_head_names(_made):
    """Each at least once: a gain on a frame of the trial and at its end, a loss, a gain past the
    maximum and a loss past zero refused; hand tokens given and taken, during a run and before one; a
    full row exchanged whole, and one held to the size's maximum keeping two; an exchange
    refused; tokens paid out by a person, in a pause and between runs; and tokens lost, as the next run
    started and as the session ended. No `exchange_owed`: a rig has none."""
    _, _, folder = _made
    lines = _rows(folder / "xcon" / "trials.jsonl")
    controls = _rows(folder / "xcon" / "controls.jsonl")
    ends = [row for row in _rows(folder / "xcon" / "runs.jsonl") if row["event"] == "end"]
    changes = [change for line in lines for change in line["tokens"]["changes"]]
    assert {(change["kind"], change["reason"]) for change in changes} == {
        ("gain", "action:landed"), ("gain", "correct"), ("loss", "wrong_target"),
        ("refused", "action:landed"), ("refused", "correct"), ("refused", "wrong_target"),
        ("exchange", "every 4 trials")}

    def of(kind):
        return [row for row in controls if row["kind"] == kind]

    assert [(row["spent"], row["kept"]) for row in of("exchange")] == [(6, 0), (4, 2)]
    assert [(row["count"], row["trial_number"]) for row in of("tokens")] == [(3, 10), (-1, 12), (1, 19)]
    (refused,) = of("exchange_refused")
    assert refused["balance"] == 6 and "pays nothing" in refused["why"]
    assert [(row["spent"], row["kept"], row["trial_number"]) for row in of("payout")] == [
        (4, 0, 15), (6, 0, None)]
    assert [row["count"] for row in of("tokens_lost")] == [-5, -5]
    assert of("exchange_owed") == []
    assert [end["tokens_held"] for end in ends] == [6, 5, 5]


def test_the_expected_account_is_the_records(_made):
    """`expected.json` agrees with the record, trial by trial, change by change and paid by paid
    (`disagreements`), and adds up by itself: each trial starts where the one before ended, but for the
    hand tokens and pay-outs between, and the day's fluid is the lines' and the pay-outs'."""
    tool, out, folder = _made
    expected = json.loads((out / "expected.json").read_text())
    assert tool.disagreements(folder, expected) == []
    trials = expected["trials"]
    assert [one["trial_number"] for one in trials] == list(range(1, len(trials) + 1))
    assert expected["fluid_ml"] == pytest.approx(
        sum(one["fluid_ml"] for one in trials) + sum(one["ml"] for one in expected["payouts"]))
    assert expected["given"] - expected["gone"] == 0, "every token given is accounted for"


@pytest.mark.parametrize(("name", "change", "said"), [
    ("trials.jsonl", lambda rows: rows[4]["tokens"].update(end=3), "trial 5"),
    ("trials.jsonl", lambda rows: rows[8].update(fluid_ml=0.1), "trial 9"),
    ("trials.jsonl", lambda rows: rows[1]["tokens"]["changes"].pop(), "trial 2"),
    ("trials.jsonl", lambda rows: rows.pop(), "trials"),
    ("controls.jsonl", lambda rows: rows.remove(
        next(row for row in rows if row["kind"] == "payout")), "payout"),
    ("controls.jsonl", lambda rows: next(
        row for row in rows if row["kind"] == "tokens_lost").update(count=-4), "tokens_lost"),
    ("controls.jsonl", lambda rows: rows.remove(
        next(row for row in rows if row["kind"] == "exchange_refused")), "exchange_refused"),
    ("controls.jsonl", lambda rows: next(
        row for row in rows if row["kind"] == "tokens").update(balance=9), "tokens"),
    ("controls.jsonl", lambda rows: next(
        row for row in rows if row["kind"] == "exchange").update(ml=0.4), "exchange"),
    ("runs.jsonl", lambda rows: next(
        row for row in rows if row["event"] == "end").update(tokens_held=0), "run 0"),
], ids=["balance", "fluid", "change", "line", "payout", "lost", "refused", "hand", "exchange", "run"])
def test_a_record_that_is_wrong_disagrees_with_the_account(_made, tmp_path, name, change, said):
    """One thing of the record altered in a copy, of each kind the account holds, is found, and
    said where."""
    tool, out, folder = _made
    copy = tmp_path / folder.name
    shutil.copytree(folder, copy)
    rows = _rows(copy / "xcon" / name)
    change(rows)
    (copy / "xcon" / name).write_text("".join(json.dumps(row) + "\n" for row in rows))
    found = tool.disagreements(copy, json.loads((out / "expected.json").read_text()))
    assert found and any(said in one for one in found), found


def test_an_account_whose_total_alone_is_wrong_is_found(_made):
    """Every row agreeing and the session's fluid not: the total is held to the record too."""
    tool, out, folder = _made
    expected = json.loads((out / "expected.json").read_text())
    (found,) = tool.disagreements(folder, {**expected, "fluid_ml": expected["fluid_ml"] + 0.05})
    assert found.startswith("fluid: "), found


def test_a_session_that_is_not_its_accounts_is_refused_and_its_account_never_written(
        tmp_path, monkeypatch):
    tool = _tool()
    meant = tool.account()
    monkeypatch.setattr(tool, "account", lambda: {**meant, "fluid_ml": 0.0})
    with pytest.raises(SystemExit, match="not what the script's account says"):
        tool.session(tmp_path / "sample", start=WALL)
    assert not (tmp_path / "sample" / "expected.json").exists()


def test_the_account_is_worked_out_without_the_record_or_the_bank():
    """The account is a check only while it is its own: worked out from the script alone, before any
    session, by code that names neither the bank, the size table nor the exchange."""
    tool = _tool()
    first, second = tool.account(), tool.account()
    assert first == second and first["trials"]
    source = (ROOT / "tools" / "token_session.py").read_text()
    for module in ("wl_xcon.tokens", "wl_xcon.exchange", "wl_xcon.sizes", "wl_xcon.rewardrules"):
        assert module not in source
    for name in ("tokens", "exchange", "sizes", "rewardrules"):
        assert not hasattr(tool, name), name


def test_the_tool_refuses_a_folder_that_is_there(tmp_path, capsys):
    """It writes only a new folder, and leaves one that is there as it was."""
    (tmp_path / "kept").write_text("mine")
    with pytest.raises(SystemExit):
        _tool().main([str(tmp_path)])
    assert "is there already" in capsys.readouterr().err
    assert [path.name for path in tmp_path.iterdir()] == ["kept"]
