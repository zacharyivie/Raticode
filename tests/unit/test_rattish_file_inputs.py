"""File inputs: compiling them, copying the file into the run folder, and reusing the copy."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from gofer.rattish import file_inputs
from gofer.rattish.artifacts import compile_rattish_file
from gofer.rattish.diagnostics import RattishError
from gofer.rattish.file_inputs import (
    DEFAULT_MAX_SIZE,
    FileInputError,
    FileInputSpec,
    _copy_into,
    _link_or_copy,
    _private_dir,
    accepts,
    check_file,
    file_input_specs,
    missing_copies,
    new_upload_path,
    parse_size,
    remove_orphaned_files,
    remove_tree,
    run_files_dir,
    safe_file_name,
    stage_file_inputs,
    sweep_uploads,
    uploads_dir,
)
from gofer.rattish.preflight import run_preflight
from gofer.rattish.run_service import (
    RattishResumeRefused,
    rerun_rattish_run,
    resume_rattish_run,
    run_rattish_file,
)
from gofer.rattish.run_values import delete_run_files, saved_values_path
from gofer.rattish.runtime import DEFAULT_NODE_HANDLERS, HandlerResult, NodeHandlerRegistry
from gofer.rattish.workspaces import RegisteredWorkflow, create_registered_workflow

SOURCE = """Rattish: 1
Workflow:
  name: Summarize a file
  inputs:
    document:
      schema: {"type": "string", "format": "file"}
      required: true
      accept: [".txt", "application/pdf"]
      max-size: 1 KB
Node read:
  type: bash-command
  command: cat "$DOCUMENT"
  with:
    document: input.document
  to: report
Node report:
  type: bash-command
  command: report
  needs: read
"""


class Fake:
    """Records the file each node saw, and fails nodes on demand."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str, str]] = []
        self.fail: set[str] = set()

    async def __call__(self, node, context, bindings) -> HandlerResult:
        path = str(context.workflow_inputs.get("document"))
        self.seen.append((node["id"], path, Path(path).read_text(encoding="utf-8")))
        result = {"stdout": node["id"], "stderr": "", "exit_code": 0, "truncated": False}
        if node["id"] in self.fail:
            self.fail.discard(node["id"])
            return HandlerResult(False, {**result, "exit_code": 1})
        return HandlerResult(True, result)

    def handlers(self) -> NodeHandlerRegistry:
        return NodeHandlerRegistry(
            {**DEFAULT_NODE_HANDLERS._handlers, "raticode.bash_command": self}
        )


def workflow(tmp_path: Path, source: str = SOURCE) -> tuple[Path, RegisteredWorkflow]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    base = tmp_path / "data"
    registered = create_registered_workflow(project, "Summarize", registry_dir=base)
    registered.entrypoint.write_text(source, encoding="utf-8")
    return base, registered


async def run(base: Path, registered: RegisteredWorkflow, fake: Fake, **options: Any):
    return await run_rattish_file(
        registered.entrypoint, data_dir=base, handlers=fake.handlers(), **options
    )


def compile_source(tmp_path: Path, inputs: str) -> Any:
    path = tmp_path / "check.rattish"
    path.write_text(
        "Rattish: 1\nWorkflow:\n  name: Check\n  inputs:\n"
        + inputs
        + "Node a:\n  type: bash-command\n  command: echo\n",
        encoding="utf-8",
    )
    return compile_rattish_file(path, data_dir=tmp_path / "data")


def test_a_file_input_compiles_with_its_accept_list_and_size(tmp_path: Path) -> None:
    _base, registered = workflow(tmp_path)
    compiled = compile_rattish_file(registered.entrypoint, data_dir=tmp_path / "data")
    (declaration,) = compiled.ir["workflow"]["inputs"]
    assert declaration["file"] == {"accept": [".txt", "application/pdf"], "max_size": 1024}
    assert file_input_specs(compiled.ir) == {
        "document": FileInputSpec("document", (".txt", "application/pdf"), 1024)
    }


def test_a_file_input_defaults_to_any_file_up_to_20_mb(tmp_path: Path) -> None:
    compiled = compile_source(
        tmp_path, '    doc:\n      schema: {"type": "string", "format": "file"}\n'
    )
    assert compiled.ir["workflow"]["inputs"][0]["file"] == {
        "accept": [],
        "max_size": 20 * 1024 * 1024,
    }
    assert DEFAULT_MAX_SIZE == 20 * 1024 * 1024


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        (
            '    doc:\n      schema: {"type": "string"}\n      accept: [".pdf"]\n',
            "accept applies only to file inputs",
        ),
        (
            '    doc:\n      schema: {"type": "string", "format": "file"}\n'
            '      default: "a.txt"\n',
            "can't have a default",
        ),
        (
            '    doc:\n      schema: {"type": "string", "format": "file"}\n      accept: ["pdf"]\n',
            "isn't a file extension or a MIME pattern",
        ),
        (
            '    doc:\n      schema: {"type": "string", "format": "file"}\n      max-size: 2 GB\n',
            "at most 1 GB",
        ),
        (
            '    doc:\n      schema: {"type": "array", "items": '
            '{"type": "string", "format": "file"}}\n',
            "works only on the input's own schema",
        ),
    ],
)
def test_file_input_mistakes_are_compile_errors(tmp_path: Path, inputs: str, message: str) -> None:
    with pytest.raises(RattishError) as caught:
        compile_source(tmp_path, inputs)
    assert any(message in item.message for item in caught.value.diagnostics)


def test_sizes_and_accept_patterns() -> None:
    assert parse_size("5 MB") == (5 * 1024 * 1024, None)
    assert parse_size(2048) == (2048, None)
    assert parse_size("1.5kb") == (1536, None)
    assert parse_size("lots")[1]
    spec = FileInputSpec("doc", (".md", "image/*"))
    assert accepts(spec, "Notes.MD")
    assert accepts(spec, "photo.png")
    assert not accepts(spec, "report.pdf")
    assert accepts(spec, "upload.bin", "image/heic")
    assert safe_file_name("../../etc/passwd") == "passwd"
    assert safe_file_name("..hidden\x00.txt") == "hidden.txt"
    assert safe_file_name("") == "file"


def test_safe_file_name_cuts_long_names_and_drops_folders() -> None:
    long_pdf = safe_file_name("a" * 296 + ".pdf")
    assert len(long_pdf.encode("utf-8")) == 160 and long_pdf.endswith(".pdf")
    # Multibyte text is cut by bytes, a whole character at a time.
    wide = safe_file_name("日" * 100 + ".pdf")
    assert wide == "日" * 52 + ".pdf" and len(wide.encode("utf-8")) == 160
    assert safe_file_name("x" * 300) == "x" * 160
    # A suffix longer than 16 characters isn't kept as one.
    assert safe_file_name("a" * 200 + "." + "b" * 20) == "a" * 160
    assert safe_file_name("...") == "file"
    assert safe_file_name("...", "input") == "input"
    assert safe_file_name("..\\..\\evil.sh") == "evil.sh"


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_private_dir_refuses_a_symlink_in_place_of_the_folder(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "run.files"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(FileInputError, match="couldn't make a private folder"):
        _private_dir(link)
    assert link.is_symlink()


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_remove_tree_removes_a_symlink_without_touching_its_target(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "run.files"
    link.symlink_to(target, target_is_directory=True)
    remove_tree(link)
    assert not link.is_symlink() and not link.exists()
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"
    remove_tree(link)  # Already gone: nothing to do.


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_copy_refuses_a_fifo_and_leaves_no_copy(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe.txt"
    os.mkfifo(fifo)
    destination = tmp_path / "copy.txt"
    with pytest.raises(FileInputError, match="is not a file"):
        _copy_into(fifo, destination, FileInputSpec("doc"))
    assert not destination.exists()


def test_copy_refuses_a_source_that_grows_past_max_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "growing.txt"
    source.write_bytes(b"x" * 10)
    destination = tmp_path / "copy.txt"
    check_size = file_inputs._check_size

    def grow_after_check(spec: FileInputSpec, name: str, size: int) -> None:
        # The size checked when the file was opened passes; then the file grows.
        check_size(spec, name, size)
        with source.open("ab") as handle:
            handle.write(b"y" * 30)

    monkeypatch.setattr(file_inputs, "_check_size", grow_after_check)
    with pytest.raises(FileInputError, match="grew past 20 bytes while it was copied"):
        _copy_into(source, destination, FileInputSpec("doc", max_size=20))
    assert not destination.exists()


def test_link_or_copy_falls_back_to_a_copy_when_linking_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "earlier.txt"
    source.write_text("first", encoding="utf-8")
    destination = tmp_path / "copy.txt"

    def no_links(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", no_links)
    digest = _link_or_copy(source, destination, FileInputSpec("doc"))
    assert destination.read_text(encoding="utf-8") == "first"
    assert not os.path.samefile(source, destination)
    assert digest == hashlib.sha256(b"first").hexdigest()
    # A source that can't be looked at is copied, which says it can't be read.
    with pytest.raises(FileInputError, match="can't be read"):
        _link_or_copy(tmp_path / "gone.txt", tmp_path / "other.txt", FileInputSpec("doc"))


def file_ir(accept: list[str]) -> dict[str, Any]:
    return {
        "workflow": {
            "inputs": [
                {
                    "name": "doc",
                    "schema": {"type": "string", "format": "file"},
                    "file": {"accept": accept, "max_size": 1024},
                }
            ]
        }
    }


def earlier_run(tmp_path: Path) -> tuple[Path, Path]:
    """An earlier run's record and its copy of a file for input ``doc``."""
    runs = tmp_path / "runs"
    runs.mkdir()
    earlier = runs / "earlier.json"
    earlier.write_text("{}", encoding="utf-8")
    copy = run_files_dir(earlier) / "doc" / "notes.txt"
    copy.parent.mkdir(parents=True)
    copy.write_text("first", encoding="utf-8")
    return earlier, copy


def test_a_dot_dot_path_is_not_an_earlier_runs_copy(tmp_path: Path) -> None:
    earlier, copy = earlier_run(tmp_path)
    record = earlier.parent / "later.json"
    data = tmp_path / "data"
    # String-wise this is inside the earlier run's files folder; really it's tmp_path/evil.sh.
    escape = f"{run_files_dir(earlier)}/../../evil.sh"
    (tmp_path / "evil.sh").write_text("echo hi", encoding="utf-8")
    with pytest.raises(FileInputError, match="isn't a kind of file this input takes"):
        stage_file_inputs(
            file_ir([".txt"]), {"doc": escape}, record, data_dir=data, reuse_from=earlier
        )
    assert not run_files_dir(record).exists()

    # A file that fits is checked and copied like any other path, never linked.
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    staged = stage_file_inputs(
        file_ir([".txt"]),
        {"doc": f"{run_files_dir(earlier)}/../../outside.txt"},
        record,
        data_dir=data,
        reuse_from=earlier,
    )
    staged_copy = Path(staged.inputs["doc"])
    assert staged_copy == run_files_dir(record) / "doc" / "outside.txt"
    assert staged_copy.read_text(encoding="utf-8") == "outside"
    assert not os.path.samefile(outside, staged_copy)
    # The earlier run's real copy still counts as its copy.
    assert missing_copies(None, {"doc": str(copy)}, earlier) == []
    assert missing_copies(None, {"doc": f"{run_files_dir(earlier)}/../../gone.txt"}, earlier) == []
    assert missing_copies(None, {"doc": str(copy.with_name("gone.txt"))}, earlier) == ["doc"]


def test_an_earlier_runs_copy_is_reused(tmp_path: Path) -> None:
    earlier, copy = earlier_run(tmp_path)
    record = earlier.parent / "later.json"
    staged = stage_file_inputs(
        file_ir([".txt"]), {"doc": str(copy)}, record, data_dir=tmp_path, reuse_from=earlier
    )
    reused = run_files_dir(record) / "doc" / "notes.txt"
    assert staged.inputs == {"doc": str(reused)}
    assert reused.read_text(encoding="utf-8") == "first"
    digest = hashlib.sha256(b"first").hexdigest()
    assert staged.contents == {str(reused): f"file:doc/notes.txt#sha256:{digest}"}


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_staging_refuses_a_symlinked_files_folder(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("first", encoding="utf-8")
    target = tmp_path / "elsewhere"
    target.mkdir()
    runs = tmp_path / "runs"
    runs.mkdir()
    record = runs / "run.json"
    run_files_dir(record).symlink_to(target, target_is_directory=True)
    with pytest.raises(FileInputError, match="couldn't make a private folder"):
        stage_file_inputs(file_ir([".txt"]), {"doc": str(source)}, record, data_dir=tmp_path)
    # The link is removed and the folder it pointed to is left alone.
    assert not run_files_dir(record).is_symlink()
    assert target.is_dir() and list(target.iterdir()) == []


def test_check_file_explains_each_refusal(tmp_path: Path) -> None:
    spec = FileInputSpec("doc", (".txt",), 10)
    (tmp_path / "ok.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "big.txt").write_text("x" * 11, encoding="utf-8")
    (tmp_path / "pic.png").write_bytes(b"png")
    assert check_file(spec, "ok.txt", base=tmp_path) == (tmp_path / "ok.txt").resolve()
    with pytest.raises(FileInputError, match="doesn't exist"):
        check_file(spec, "gone.txt", base=tmp_path)
    with pytest.raises(FileInputError, match="is not a file"):
        check_file(spec, str(tmp_path))
    with pytest.raises(FileInputError, match="11 bytes, more than the 10 bytes"):
        check_file(spec, "big.txt", base=tmp_path)
    with pytest.raises(FileInputError, match=r"isn't a kind of file this input takes \(\.txt\)"):
        check_file(spec, "pic.png", base=tmp_path)


@pytest.mark.anyio
async def test_a_run_copies_the_file_owner_only_and_binds_the_copy(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    original = tmp_path / "notes.txt"
    original.write_text("first", encoding="utf-8")
    fake = Fake()
    result = await run(base, registered, fake, workflow_inputs={"document": str(original)})
    assert result.status == "passed", result.document.get("error")
    folder = run_files_dir(result.path)
    copy = folder / "document" / "notes.txt"
    assert fake.seen[0] == ("read", str(copy), "first")
    assert copy.read_text(encoding="utf-8") == "first"
    if sys.platform != "win32":
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert stat.S_IMODE((folder / "document").stat().st_mode) == 0o700
    saved = json.loads(saved_values_path(result.path).read_text(encoding="utf-8"))
    assert saved["inputs"] == {"document": str(copy)}
    # The run list reads *.json records; the files folder is not one of them.
    assert sorted(p.name for p in result.path.parent.glob("*.json")) == [result.path.name]


@pytest.mark.anyio
async def test_unsuitable_files_end_the_run_as_invalid_inputs(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    (tmp_path / "big.txt").write_text("x" * 2000, encoding="utf-8")
    (tmp_path / "pic.png").write_bytes(b"png")
    fake = Fake()
    for value, message in (
        (str(tmp_path / "missing.txt"), "doesn't exist"),
        (str(tmp_path / "big.txt"), "more than the 1 KB"),
        (str(tmp_path / "pic.png"), "isn't a kind of file"),
    ):
        result = await run(base, registered, fake, workflow_inputs={"document": value})
        assert result.status == "invalid_inputs"
        assert message in result.document["error"]["message"]
        assert not run_files_dir(result.path).exists()
    assert fake.seen == []


@pytest.mark.anyio
async def test_resume_and_run_again_reuse_the_copy_not_the_original(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    original = tmp_path / "notes.txt"
    original.write_text("first", encoding="utf-8")
    fake = Fake()
    fake.fail.add("report")
    failed = await run(base, registered, fake, workflow_inputs={"document": str(original)})
    assert failed.status == "failed"
    # Later edits to the original can't change the run, and neither can deleting it.
    original.write_text("second", encoding="utf-8")
    original.unlink()
    fake.seen.clear()
    resumed = await resume_rattish_run(
        registered.entrypoint, failed.document, data_dir=base, handlers=fake.handlers()
    )
    assert resumed.status == "passed"
    resumed_copy = run_files_dir(resumed.path) / "document" / "notes.txt"
    assert fake.seen == [("report", str(resumed_copy), "first")]

    fake.seen.clear()
    again = await rerun_rattish_run(
        registered.entrypoint, failed.document, data_dir=base, handlers=fake.handlers()
    )
    assert again.status == "passed"
    again_copy = run_files_dir(again.path) / "document" / "notes.txt"
    assert [item[1:] for item in fake.seen] == [(str(again_copy), "first")] * 2

    # Each run owns its copy, so deleting the first run keeps the others' files.
    delete_run_files(failed.path)
    assert not run_files_dir(failed.path).exists()
    assert resumed_copy.read_text(encoding="utf-8") == "first"
    assert again_copy.read_text(encoding="utf-8") == "first"


@pytest.mark.anyio
async def test_a_run_whose_copy_is_gone_says_so(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    original = tmp_path / "notes.txt"
    original.write_text("first", encoding="utf-8")
    fake = Fake()
    fake.fail.add("read")
    failed = await run(base, registered, fake, workflow_inputs={"document": str(original)})
    for path in run_files_dir(failed.path).rglob("*.txt"):
        path.unlink()
    with pytest.raises(RattishResumeRefused, match="copy of the file for input 'document'"):
        await resume_rattish_run(
            registered.entrypoint, failed.document, data_dir=base, handlers=fake.handlers()
        )
    with pytest.raises(RattishResumeRefused, match="choose the file again"):
        await rerun_rattish_run(
            registered.entrypoint, failed.document, data_dir=base, handlers=fake.handlers()
        )


@pytest.mark.anyio
async def test_a_phone_upload_is_used_once_and_stale_ones_are_swept(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    upload = new_upload_path(base, "u1", "shared.txt")
    upload.write_text("from phone", encoding="utf-8")
    fake = Fake()
    result = await run(base, registered, fake, workflow_inputs={"document": str(upload)})
    assert result.status == "passed"
    assert not upload.parent.exists()
    assert fake.seen[0][2] == "from phone"

    stale = new_upload_path(base, "u2", "old.txt")
    stale.write_text("old", encoding="utf-8")
    fresh = new_upload_path(base, "u3", "new.txt")
    fresh.write_text("new", encoding="utf-8")
    old = time.time() - 7200
    os.utime(stale.parent, (old, old))
    sweep_uploads(base)
    assert not stale.parent.exists() and fresh.exists()
    assert uploads_dir(base).exists()


def test_orphaned_files_folders_are_swept_after_a_grace_period(tmp_path: Path) -> None:
    (tmp_path / "kept.json").write_text("{}", encoding="utf-8")
    (tmp_path / "kept.files").mkdir()
    (tmp_path / "gone.files" / "doc").mkdir(parents=True)
    (tmp_path / "new.files").mkdir()
    old = time.time() - 3600
    os.utime(tmp_path / "gone.files", (old, old))
    assert remove_orphaned_files(tmp_path) == ["gone"]
    assert (tmp_path / "kept.files").exists() and (tmp_path / "new.files").exists()


def test_preflight_for_a_trigger_names_a_required_file_input(tmp_path: Path) -> None:
    base, registered = workflow(tmp_path)
    compiled = compile_rattish_file(registered.entrypoint, data_dir=base)
    manual = run_preflight(compiled.ir, data_dir=base)
    assert not any(
        item.code == "RATTISH_PREFLIGHT_FILE_INPUT_UNFILLED" for item in manual.diagnostics
    )
    triggered = run_preflight(compiled.ir, data_dir=base, triggered=True)
    (problem,) = [
        item
        for item in triggered.diagnostics
        if item.code == "RATTISH_PREFLIGHT_FILE_INPUT_UNFILLED"
    ]
    assert "can't fill the required file input 'document'" in problem.message
    assert not triggered.ready


def test_a_trigger_refuses_file_inputs(tmp_path: Path) -> None:
    from gofer.rattish.triggers import TriggerError, _clean_inputs

    base, registered = workflow(tmp_path)
    ir = compile_rattish_file(registered.entrypoint, data_dir=base).ir
    with pytest.raises(TriggerError, match="a trigger has nobody to choose one"):
        _clean_inputs({}, ir)
    with pytest.raises(TriggerError, match="can't fill file input 'document'"):
        _clean_inputs({"document": "/tmp/a.txt"}, ir)
    optional = json.loads(json.dumps(ir))
    optional["workflow"]["inputs"][0]["required"] = False
    assert _clean_inputs({}, optional) == {}
