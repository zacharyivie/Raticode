"""Checks that span the desktop and the phone app in mobile/android."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PHONE_IDENTITIES = ROOT / "mobile/android/protocol/probes/public-test-identities"
DESKTOP_IDENTITIES = ROOT / "tests/fixtures/device_protocol"


def desktop_name(phone_name: str) -> str:
    # The two apps name the same dummy files differently.
    for peer in ("desktop", "mobile", "expired", "other", "p384"):
        if phone_name == f"{peer}.cert.pem":
            return f"{peer}-test-only.cert.pem"
        if phone_name == f"{peer}.test-key.pem":
            return f"{peer}-test-only.key.pem"
    return phone_name


def test_the_protocol_has_one_copy() -> None:
    assert (ROOT / "src/gofer/devices/protocol/v2/SHA256SUMS").is_file()
    assert not (ROOT / "mobile/android/protocol/v2").exists()


@pytest.mark.parametrize(
    "phone_file",
    [p for p in sorted(PHONE_IDENTITIES.iterdir()) if p.name != "SHA256SUMS"],
    ids=lambda p: p.name,
)
def test_both_apps_share_the_same_dummy_identities(phone_file: Path) -> None:
    assert (
        phone_file.read_bytes() == (DESKTOP_IDENTITIES / desktop_name(phone_file.name)).read_bytes()
    )


PHONE_SOURCE = ROOT / "mobile/android/app/src/main/java/dev/raticode/mobile"
_STRING = r'"(?:[^"\\]|\\.)*"'
_DECLARATION = re.compile(r"\b(?:object|class|interface)\s+([A-Z]\w*)")
_CONSTANT = re.compile(rf"\bconst val (\w+)\s*=\s*({_STRING})")
_SET = re.compile(r"\bval (\w+)\s*=\s*setOf\(")
_OP = rf"{_STRING}|[A-Z]\w*\.[A-Z][A-Z0-9_]*"


class PhoneSymbols:
    """The phone's string constants and ``setOf`` sets, by owning object or class and name.

    Kotlin constants are read from the source, so a Python test can check which desktop
    operations the phone sends without building the app.
    """

    def __init__(self, source: Path) -> None:
        self.constants: dict[tuple[str, str], str] = {}
        self.sets: dict[tuple[str, str], tuple[str, str]] = {}
        for path in sorted(source.rglob("*.kt")):
            text = path.read_text(encoding="utf-8")
            owners = [(m.start(), m.group(1)) for m in _DECLARATION.finditer(text)]

            def owner(position: int, owners: list[tuple[int, str]] = owners) -> str:
                return next((name for start, name in reversed(owners) if start < position), "")

            for match in _CONSTANT.finditer(text):
                self.constants[owner(match.start()), match.group(1)] = match.group(2)[1:-1]
            for match in _SET.finditer(text):
                depth, end = 1, match.end()
                while depth:
                    depth += {"(": 1, ")": -1}.get(text[end], 0)
                    end += 1
                added = re.match(r"(?:\s*\+\s*[\w.]+)*", text[end:]).group(0)
                expression = text[match.end() : end - 1] + "," + added.replace("+", ",")
                self.sets[owner(match.start()), match.group(1)] = (owner(match.start()), expression)

    def resolve(self, token: str, context: str = "") -> set[str]:
        token = token.strip()
        if token.startswith('"'):
            return {token[1:-1]}
        owner, _, name = token.rpartition(".")
        key = (owner or context, name)
        if key in self.constants:
            return {self.constants[key]}
        if key in self.sets:
            home, expression = self.sets[key]
            items = re.findall(rf"{_STRING}|[\w.]+", expression)
            return set().union(*(self.resolve(item, home) for item in items))
        raise AssertionError(f"The test can't find the phone's {token} in {PHONE_SOURCE}.")


@pytest.mark.parametrize(
    ("call", "sets"),
    [
        # LiveClient.desktopAction starts with require(op in DesktopViews.ACTIONS).
        (r"desktopAction\(", ("ACTIONS",)),
        # LiveClient.openDesktop starts with require(op in DesktopViews.READS).
        (r"openDesktop\(", ("READS",)),
        # IncomingValidation drops a desktop.result whose op isn't in DesktopViews.OPERATIONS.
        (r'queueDesktop\(\s*"desktop\.\w+",', ("READS", "ACTIONS")),
    ],
    ids=["desktopAction", "openDesktop", "queueDesktop"],
)
def test_every_desktop_op_the_phone_sends_is_one_it_allows(
    call: str, sets: tuple[str, ...]
) -> None:
    # A tap or screen that sends an op missing from these sets throws on the main thread and
    # closes the whole app. Opening an unread conversation thread did this: it marks the
    # thread read with RemConversations.CHANGE, which DesktopViews.ACTIONS left out.
    symbols = PhoneSymbols(PHONE_SOURCE)
    allowed = set().union(*(symbols.resolve(f"DesktopViews.{name}") for name in sets))
    sent: dict[str, set[str]] = {}
    for path in sorted(PHONE_SOURCE.rglob("*.kt")):
        for match in re.finditer(rf"\b{call}\s*({_OP})", path.read_text("utf-8")):
            for op in symbols.resolve(match.group(1)):
                sent.setdefault(op, set()).add(f"{path.name}: {match.group(1)}")
    assert len(sent) > 5, f"The test found too few {call} calls; has the phone code moved?"
    missing = {op: sorted(where) for op, where in sent.items() if op not in allowed}
    assert not missing, f"Add these to DesktopViews.{' or '.join(sets)}: {missing}"
    desktop = "\n".join(p.read_text("utf-8") for p in (ROOT / "src/gofer/devices").glob("*.py"))
    unknown = sorted(op for op in sent if f'"{op}"' not in desktop)
    assert not unknown, f"The desktop never names these phone operations: {unknown}"


def test_contract_script_reads_the_desktop_copy() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "mobile/android/scripts/check-contract.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "v2 fixtures" in result.stdout
