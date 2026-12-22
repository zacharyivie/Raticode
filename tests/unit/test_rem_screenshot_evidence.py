"""Where a worker's screenshots go, and what the screenshot review does when they're in
Raticode's data folder.

Run 7d6aade6 (18 Dec): a worker you watched had no evidence folder, saved its two
screenshots in ``<data>/evidence/rtcu-five-fixes/`` and linked them. Links into the data
folder get no attachment, so the review's gate saw no linked screenshots and sent the work
back saying "your result doesn't link them". The worker linked the same files again, the
send-back came back word for word and the run stopped. Every worker turn now gets an
evidence folder, images it links from the data folder are copied there before the review,
the send-back says where they are, and a send-back Raticode caused uses no repair.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.ui import rem_ui_review as ui_review
from gofer.ui.rem_home import RemHome
from gofer.ui.rem_home_turn import TurnRunner
from gofer.ui.scratch_cleanup import evidence_folder
from tests.unit.test_rem_home import home, recipe, wait_run  # noqa: F401
from tests.unit.test_rem_home_landing import shell
from tests.unit.test_rem_ui_review import PNG, claude_read, project, run_task, stored

EVIDENCE_RULE = re.compile(r"evidence you link in (\S+)\. Never save evidence anywhere else")


def _png(path: Path, tag: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PNG + tag.encode())
    return path


def _links(paths: list[Path]) -> str:
    return "Fixed the bar.\n" + "".join(f"- [{p.name}](<{p}>)\n" for p in paths)


def wire(
    home: RemHome,  # noqa: F811
    root: Path,
    save: Any,
) -> dict[str, list[Any]]:
    """A worker that changes the UI, saves screenshots with ``save(turn, instructions,
    messages)`` (which returns their paths) and links them, and a reviewer that opens
    exactly the files the worker linked, as the 7d6aade6 reviewer did, and passes."""
    calls: dict[str, list[Any]] = {"work": [], "review": [], "links": []}

    async def source(**kwargs: Any):
        instructions = kwargs["agent_instructions"]
        if "independent read-only reviewer" in instructions:
            calls["review"].append(instructions)
            turn = len(calls["review"])
            shots = calls["links"][-1]
            for i, shot in enumerate(shots):
                for trace in claude_read(f"toolu_{turn}_{i}", shot):
                    yield {"type": "thought", "text": "Read", "trace": trace}
            body = {
                "criteria": [{"id": "check", "result": "pass", "evidence": "Saw it"}],
                "findings": [],
                "feedback": "",
                "ui_review": {
                    "result": "pass",
                    "screenshots": [str(s) for s in shots],
                    "final_screenshot": str(shots[0]),
                    "problems": [],
                },
            }
            yield {"type": "final", "message": {"body": json.dumps(body)}}
            return
        calls["work"].append(kwargs)
        turn = len(calls["work"])
        (root / "bar.css").write_text(f".bar {{ gap: {turn}rem; }}\n")
        shots = save(turn, instructions, kwargs["messages"])
        calls["links"].append(shots)
        yield shell("npm test")
        yield {"type": "final", "message": {"body": _links(shots)}}

    home.source = source
    return calls


def test_the_7d6aade6_run_lands_with_screenshots_linked_from_the_data_folder(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Before: every review passed and opened both screenshots, yet the work went back
    with "your result doesn't link them" until the repeat stopped the run. Now the linked
    images are copied into the run's evidence folder before the review, the reviewer is
    handed the copies, and its look at the originals counts: one worker turn, one review."""
    root = project(tmp_path)
    made = home.data_dir / "evidence" / "rtcu-five-fixes"

    def save(turn: int, instructions: str, messages: list[Any]) -> list[Path]:
        return [
            _png(made / "bar-message-dismiss.png", "dismiss"),
            _png(made / "settings-quiet-timeout-light.png", "quiet"),
        ]

    calls = wire(home, root, save)
    run = run_task(home, root)
    assert run["state"] == "succeeded", run.get("finish_recap") or run.get("review_feedback")
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    record = stored(home)
    evidence = evidence_folder(home.data_dir, record["id"])
    copies = [evidence / "bar-message-dismiss.png", evidence / "settings-quiet-timeout-light.png"]
    assert [c.read_bytes() for c in copies] == [(made / c.name).read_bytes() for c in copies], (
        sorted(evidence.iterdir())
    )
    # The reviewer was told to open the copies, which its sandbox can read.
    assert all(str(c) in calls["review"][0] for c in copies)
    kept = Path(record["ui_screenshot"]["path"])
    assert kept.read_bytes() == (made / "bar-message-dismiss.png").read_bytes()
    assert record["repair_count"] == 0


def test_a_worker_you_watch_is_told_its_evidence_folder_and_screenshots_there_count(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """A watched worker isn't sandboxed and used to get no evidence folder at all, so
    workers made one up in the data folder. It now gets the run's folder, the rule not to
    save elsewhere in the data folder, and what it saves there survives its turn."""
    root = project(tmp_path)
    named: list[Path] = []

    def save(turn: int, instructions: str, messages: list[Any]) -> list[Path]:
        found = EVIDENCE_RULE.search(instructions)
        assert found, instructions[-3000:]
        folder = Path(found[1])
        # The folder is there for the worker before its turn starts.
        assert folder.is_dir()
        named.append(folder)
        return [_png(folder / "bar.png", "bar")]

    calls = wire(home, root, save)
    run = run_task(home, root)
    assert run["state"] == "succeeded", run.get("finish_recap") or run.get("review_feedback")
    assert len(calls["work"]) == 1 and len(calls["review"]) == 1
    record = stored(home)
    assert named == [evidence_folder(home.data_dir, record["id"])]
    assert (named[0] / "bar.png").read_bytes() == PNG + b"bar"
    # Not sandboxed: the evidence folder is the only part of the run's folder kept.
    assert sorted(p.name for p in named[0].parent.iterdir()) == ["evidence"]
    # Its Codex and Copilot turns are granted this folder (chat._worker_evidence).
    work = calls["work"][0]["workflow"]["remManagedTask"]
    assert work["savesRunEvidence"] is True and work["runId"] == record["id"]


def test_a_send_back_raticode_caused_says_where_the_screenshots_go_and_uses_no_repair(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """Screenshots the worker links from the data folder that can't be copied (here ones
    left from earlier work, older than the run) go back with the real cause and the
    evidence folder to use. The worker first sends the same result again, as the 7d6aade6
    worker did; that no longer stops the run, and neither send-back uses a repair."""
    root = project(tmp_path)
    old = _png(home.data_dir / "evidence" / "earlier" / "bar.png", "earlier")
    past = time.time() - 3600
    os.utime(old, (past, past))

    def save(turn: int, instructions: str, messages: list[Any]) -> list[Path]:
        if turn < 3:
            return [old]
        # Third time it does what the send-back says.
        found = re.search(r"in your evidence folder, (\S+),", messages[-1]["body"])
        assert found, messages[-1]["body"]
        return [_png(Path(found[1]) / "bar.png", "now")]

    calls = wire(home, root, save)
    run = run_task(home, root)
    assert run["state"] == "succeeded", run.get("finish_recap") or run.get("review_feedback")
    assert len(calls["work"]) == 3
    record = stored(home)
    evidence = evidence_folder(home.data_dir, record["id"])
    for work in calls["work"][1:]:
        sent = work["messages"][-1]["body"]
        assert "they're in Raticode's data folder" in sent and f"- {old}" in sent, sent
        assert f"in your evidence folder, {evidence}," in sent
        assert "doesn't link them" not in sent
    assert record["repair_count"] == 0 and record["evidence_resends"] == 2
    # Nothing older than the run was copied.
    assert not (evidence / "bar-2.png").exists()
    assert Path(record["ui_screenshot"]["path"]).read_bytes() == PNG + b"now"


def test_a_send_back_raticode_caused_is_bounded(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
):
    """A worker that never moves them gets two free send-backs, then the usual repairs and
    the repeat guard, so the run still stops."""
    root = project(tmp_path)
    old = _png(home.data_dir / "evidence" / "earlier" / "bar.png", "earlier")
    past = time.time() - 3600
    os.utime(old, (past, past))
    calls = wire(home, root, lambda turn, instructions, messages: [old])
    run = run_task(home, root)
    assert run["state"] == "blocked", run
    # Two free send-backs, one charged one, then the identical result stops the run.
    assert len(calls["work"]) == 4
    record = stored(home)
    assert record["evidence_resends"] == 2 and record["repair_count"] == 1
    assert "Raticode's data folder" in record["finish_recap"]


def test_collecting_copies_only_this_runs_images_from_the_data_folder(tmp_path: Path):
    data = tmp_path / "data"
    evidence = evidence_folder(data, "run-1")
    since = time.time() - 60
    shot = _png(data / "evidence" / "x" / "board.png", "board")
    secret = _png(data / "evidence" / "x" / "token-dialog.png", "secret")
    account = _png(data / "claude-accounts" / "a" / "avatar.png", "account")
    grant = _png(data / "browser-grants" / "site.png", "grant")
    old = _png(data / "rem-work" / "old.png", "old")
    os.utime(old, (since - 3600, since - 3600))
    notes = data / "evidence" / "x" / "notes.png"
    notes.write_text("not an image")
    outside = _png(tmp_path / "var-tmp" / "shot.png", "outside")
    linked = [shot, secret, account, grant, old, notes, outside]
    answer = _links(linked)

    found = ui_review.collect_screenshots(answer, data, evidence, since=since, copy=True)
    assert found.copies == [str(evidence / "board.png")]
    assert found.sources == [str(shot)]
    assert (evidence / "board.png").read_bytes() == shot.read_bytes()
    # Secret-looking names, credential folders and images older than the run stay put,
    # and are named in the send-back; a file that isn't an image and a file outside the
    # data folder (which the review counts as it is) aren't the data folder's problem.
    assert found.held == [str(secret), str(account), str(grant), str(old)]
    assert sorted(p.name for p in evidence.iterdir()) == ["board.png"]
    # The gate reads the same result again and finds the same copy.
    again = ui_review.collect_screenshots(answer, data, evidence, since=since, copy=True)
    assert again.copies == found.copies
    assert sorted(p.name for p in evidence.iterdir()) == ["board.png"]
    # Another image under the same name gets its own copy.
    _png(shot, "changed")
    changed = ui_review.collect_screenshots(answer, data, evidence, since=since, copy=True)
    assert changed.copies == [str(evidence / "board-2.png")]
    # A worker that couldn't write the data folder didn't make what it links there.
    unwatched = ui_review.collect_screenshots(answer, data, evidence, since=since, copy=False)
    assert unwatched.copies == [] and str(shot) in unwatched.held


def test_collecting_never_writes_through_a_link_in_place_of_the_evidence_folder(
    tmp_path: Path,
):
    data = tmp_path / "data"
    evidence = evidence_folder(data, "run-1")
    target = tmp_path / "elsewhere"
    target.mkdir()
    evidence.parent.mkdir(parents=True)
    evidence.symlink_to(target)
    shot = _png(data / "evidence" / "board.png", "board")
    found = ui_review.collect_screenshots(_links([shot]), data, evidence, since=None, copy=True)
    assert found.copies == [] and found.held == [str(shot)]
    assert list(target.iterdir()) == []


def test_a_folder_swapped_for_a_link_after_the_checks_never_leads_the_copy_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Nightly audit 19 Dec: the copy checked the resolved path, then opened it by name
    again. A worker that swapped a folder above the image for a link to a credential
    folder right after the checks had Raticode copy the image found there."""
    data = tmp_path / "data"
    evidence = evidence_folder(data, "run-1")
    folder = data / "rem-work" / "race"
    shot = _png(folder / "shot.png", "benign")
    keys = _png(tmp_path / "home" / ".ssh" / "shot.png", "SECRET-OUTSIDE-DATA")
    checked = ui_review._modified

    def swap(path: Path) -> float:
        # The last check before the open: swap the folder above the image for a link.
        if path == shot and folder.is_dir() and not folder.is_symlink():
            (folder / "shot.png").unlink()
            folder.rmdir()
            folder.symlink_to(keys.parent)
        return checked(path)

    monkeypatch.setattr(ui_review, "_modified", swap)
    found = ui_review.collect_screenshots(
        _links([shot]), data, evidence, since=time.time() - 60, copy=True
    )
    assert found.copies == [] and found.held == [str(shot)]
    assert not evidence.exists() or not any(b"SECRET" in p.read_bytes() for p in evidence.iterdir())


def test_the_send_back_names_the_data_folder_not_a_missing_link(tmp_path: Path):
    """The judge alone, as the 7d6aade6 gate saw it with nothing collected: the reviewer
    opened the worker's screenshots in the data folder."""
    shot = _png(tmp_path / "data" / "evidence" / "bar.png", "bar")
    other = _png(tmp_path / "var-tmp" / "other.png", "other")
    evidence = tmp_path / "data" / "rem-work" / "turn-scratch" / "run-execute" / "evidence"
    value = {"result": "pass", "screenshots": [str(shot)], "problems": []}

    def judge(traces: list[dict[str, Any]], held: list[str], rechecked: bool = True):
        return ui_review.judge(
            value,
            changed=["bar.css"],
            folders=[],
            traces=traces,
            rechecked=rechecked,
            held=held,
            evidence=evidence,
        )

    looked = claude_read("toolu_1", shot)
    assert judge(looked, [str(shot)], rechecked=False).action == "recheck"
    sent = judge(looked, [str(shot)])
    assert sent.action == "repair" and sent.raticode_caused
    assert "doesn't link them" not in sent.feedback
    assert "they're in Raticode's data folder" in sent.feedback and f"- {shot}" in sent.feedback
    assert f"in your evidence folder, {evidence}," in sent.feedback
    # Images the worker really didn't link are still the worker's to fix.
    value["screenshots"] = [str(shot), str(other)]
    both = judge(looked + claude_read("toolu_2", other), [str(shot)])
    assert both.action == "repair" and not both.raticode_caused
    assert "doesn't link them" in both.feedback and f"- {other}" in both.feedback
    assert f"in your evidence folder, {evidence}," in both.feedback
    # Nothing opened, but the worker linked screenshots in the data folder: same cause.
    value["screenshots"] = []
    unopened = judge([], [str(shot)])
    assert unopened.action == "repair" and unopened.raticode_caused
    assert "they're in Raticode's data folder" in unopened.feedback
    # A reviewer that can't take its own and found no worker screenshots it could count.
    unknown = ui_review.judge(
        {"result": "unknown", "problems": ["No display here."]},
        changed=["bar.css"],
        folders=[],
        traces=[],
        rechecked=True,
        held=[str(shot)],
        evidence=evidence,
    )
    assert unknown.action == "repair" and unknown.raticode_caused
    assert "links none" not in unknown.feedback
    assert f"in your evidence folder, {evidence}," in unknown.feedback


@pytest.mark.parametrize("saved", [True, False])
def test_a_watched_worker_turn_keeps_only_its_evidence_folder(
    home: RemHome,  # noqa: F811
    tmp_path: Path,
    saved: bool,
):
    """A watched turn has no scratch folder, so its run folder holds only the evidence
    folder it was given: kept when the worker saved something there, removed when not."""
    folder = tmp_path / "run-1-execute"
    evidence = folder / "evidence"
    shot = evidence / "board.png"
    run = {"id": "run-1", "epoch": 0, "config": {}, "recipe": {"type": "reminder"}}
    runner = TurnRunner(
        home,
        run,
        "execute",
        threading.Event(),
        identity="thread-1",
        turn_id=f"turn-{saved}",
        config={"provider": "no-accounts-provider"},
        messages=[{"id": "m1", "role": "user", "body": "Rem: Do it"}],
        instructions="Follow the task contract.",
        workflow={"remResources": {"mcpServers": []}, "remReportTheme": {"format": "html"}},
        root=tmp_path,
        permission=None,
        scratch=None,
        evidence=evidence,
        background_dir=None,
    )

    async def replaced(**kwargs: Any):
        assert evidence.is_dir()
        if saved:
            shot.write_bytes(PNG)
        yield {"type": "final", "message": {"body": f"Done: [board.png](<{shot}>)"}}

    home.source = replaced
    runner.worker(lambda event: None)
    assert runner.finished.is_set() and not runner.failures
    if saved:
        assert shot.read_bytes() == PNG
    else:
        assert not folder.exists()
