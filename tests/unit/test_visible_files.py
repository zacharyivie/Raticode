"""Files that only look secret stay visible to agents; real secrets stay hidden.

Sandboxed unattended turns can't read key files in the user's other projects and
personal folders (``agent_credentials.other_project_key_files``), and Rem's file guard
holds back secret-looking names (``rem_home.sensitive_path``, ``rem_home.secret_file``).
These tests pin both directions: ignore files, editor settings, .env templates, sample
configs, lockfiles, docs about keys, public keys, certificate-only PEM files and Keynote
decks stay readable, while .env files, private keys, AWS and Google key downloads,
OpenVPN profiles and browser sign-ins stay hidden. All keys here are synthetic.
"""

from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from gofer.core import agent_credentials
from gofer.ui.rem_home import secret_file, sensitive_path

pytestmark = pytest.mark.usefixtures("credential_guards")


def pem(label: str, body: str = "MIIBszCCAVmgAwIBAgIUSyntheticTestDataOnly") -> str:
    return f"-----BEGIN {label}-----\n{body}\n-----END {label}-----\n"


CERTIFICATE = pem("CERTIFICATE")
PRIVATE_KEY = pem("PRIVATE KEY")


def put_back_modification_time(path: Path, before: os.stat_result) -> None:
    """Restore ``path``'s times from ``before``, as a tool hiding a rewrite would. On a
    file system with coarse timestamps the rewrite can share the first write's change
    time tick, so this waits for the tick to pass and touches the times again."""
    for _ in range(100):
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        if os.stat(path).st_ctime_ns != before.st_ctime_ns:
            return
        time.sleep(0.01)
    raise AssertionError("the change time never moved")


def zip_bytes(files: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


# A Keynote deck saved as one file is a ZIP archive.
KEYNOTE = zip_bytes({"Index/Document.iwa": b"synthetic keynote deck", "Metadata/x": b"1"})

# Files an agent working on another project may need, which nothing hides.
VISIBLE = {
    ".gitignore": ".env\n*.pem\n",
    ".gitattributes": "* text=auto\n",
    ".editorconfig": "root = true\n",
    ".env.example": "API_KEY=\n",
    ".env.sample": "API_KEY=\n",
    ".env.template": "API_KEY=\n",
    ".env.local.example": "API_KEY=\n",
    ".env.tpl": "API_KEY=op://vault/item/key\n",
    ".env.tmpl": "API_KEY={{ .key }}\n",
    "example.env": "API_KEY=\n",
    ".example.env": "API_KEY=\n",
    "config.sample.yaml": "token: changeme\n",
    "settings.example.json": '{"password": ""}\n',
    "package-lock.json": '{"lockfileVersion": 3}\n',
    "uv.lock": "version = 1\n",
    "Cargo.lock": "version = 3\n",
    "docs/api-keys.md": "Create an API key and put it in .env.\n",
    "docs/private-keys.md": "Never commit a -----BEGIN PRIVATE KEY----- block.\n",
    "deploy/id_ed25519.pub": "ssh-ed25519 AAAASynthetic deploy@example\n",
    "certs/server.crt": CERTIFICATE,
    "certs/ca.pem": CERTIFICATE,
    "certs/fullchain.pem": "# Issuer: Synthetic CA\n" + CERTIFICATE + CERTIFICATE,
    "certs/public.pem": pem("PUBLIC KEY"),
    "certs/request.csr": pem("CERTIFICATE REQUEST"),
    "certs/dhparam.pem": pem("DH PARAMETERS"),
}

# Real secrets in another project, which stay hidden.
HIDDEN = {
    ".env": "API_KEY=synthetic-secret\n",
    ".env.local": "API_KEY=synthetic-secret\n",
    ".env.production": "API_KEY=synthetic-secret\n",
    ".env.tpl.local": "API_KEY=synthetic-secret\n",
    "id_ed25519": pem("OPENSSH PRIVATE KEY"),
    "keys/server.key": pem("RSA PRIVATE KEY"),
    "keys/private.pem": PRIVATE_KEY,
    "keys/encrypted.pem": pem("ENCRYPTED PRIVATE KEY"),
    # A certificate with its key in the same file.
    "keys/bundle.pem": CERTIFICATE + PRIVATE_KEY,
    # Not PEM text at all, so not known to be public.
    "keys/opaque.pem": "pem-bytes\n",
    # A block label that isn't on the public list.
    "keys/pgp.pem": pem("PGP PRIVATE KEY BLOCK"),
    # A Developer ID file stays hidden by name whatever it holds.
    "signing/devid.pem": CERTIFICATE,
    "rootkey.csv": "Access key ID,Secret access key\nAKIASYNTHETIC,synthetic\n",
    "client.ovpn": "client\n<key>\nsynthetic\n</key>\n",
    "service-account.json": '{"type": "service_account", "private_key": "x"}\n',
    "release.p12": "p12",
}


def write_files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def projects(tmp_path: Path) -> tuple[Path, Path]:
    """The turn's own project and another project beside it, each holding every file."""
    own = tmp_path / "Projects" / "own"
    other = tmp_path / "Projects" / "other"
    for root in (own, other):
        write_files(root, {**VISIBLE, **HIDDEN})
    return own.resolve(), other.resolve()


def test_files_that_only_look_secret_stay_visible_in_other_projects(tmp_path: Path) -> None:
    own, other = projects(tmp_path)

    found = set(agent_credentials.other_project_key_files([own, other], own=[own]))

    assert sorted(name for name in VISIBLE if other / name in found) == []
    assert sorted(name for name in HIDDEN if other / name not in found) == []
    # The turn's own project keeps everything, dummy keys in test fixtures included.
    assert not [path for path in found if path.is_relative_to(own)]


def test_a_certificate_that_gains_a_key_is_hidden_again(tmp_path: Path) -> None:
    own, other = projects(tmp_path)
    cert = other / "certs" / "ca.pem"
    assert cert not in agent_credentials.other_project_key_files([own, other], own=[own])

    # Rewritten in place: its folder doesn't change, the file's own stamp does.
    cert.write_text(CERTIFICATE + PRIVATE_KEY, encoding="utf-8")
    assert cert in agent_credentials.other_project_key_files([own, other], own=[own])


def test_a_rewrite_with_its_modification_time_put_back_is_read_again(tmp_path: Path) -> None:
    """A public .pem rewritten in place into a private key of the same size, with
    os.utime putting its modification time back, keeps its inode, size and
    modification time; only its change time tells the cached answer is stale."""
    cert = tmp_path / "ca.pem"
    cert.write_text(CERTIFICATE, encoding="utf-8")
    assert agent_credentials.public_by_contents(cert)
    before = os.stat(cert)

    key = pem("PRIVATE KEY", "x" * (len(CERTIFICATE) - len(pem("PRIVATE KEY", ""))))
    assert len(key) == len(CERTIFICATE)
    with open(cert, "r+", encoding="utf-8") as file:
        file.write(key)
    put_back_modification_time(cert, before)
    after = os.stat(cert)
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    )

    assert not agent_credentials.public_by_contents(cert)


def test_a_rewritten_key_download_with_its_time_put_back_is_read_again(tmp_path: Path) -> None:
    sheet = tmp_path / "export.csv"
    plain = "Name,Notes,Value,Owner,Updated\nfirst,second,third,fourth,fifth\n"
    sheet.write_text(plain, encoding="utf-8")
    assert not agent_credentials.key_file_contents(sheet)
    before = os.stat(sheet)

    keys = "Access key ID,Secret access key\nAKIASYNTHETIC,x\n"
    keys = keys + "x" * (len(plain) - len(keys))
    assert len(keys) == len(plain)
    with open(sheet, "r+", encoding="utf-8") as file:
        file.write(keys)
    put_back_modification_time(sheet, before)

    assert agent_credentials.key_file_contents(sheet)


@pytest.mark.parametrize(
    ("contents", "public"),
    [
        # A deck zipfile writes.
        (KEYNOTE, True),
        # A PEM private key behind a ZIP signature, with no central directory.
        (b"PK\x03\x04" + pem("RSA PRIVATE KEY").encode(), False),
        # A real ZIP archive with a PEM key stored, not compressed, in its start.
        (zip_bytes({"key.pem": pem("EC PRIVATE KEY").encode()}, zipfile.ZIP_STORED), False),
        # A PEM key with a ZIP archive appended, so its end looks like one.
        (pem("PRIVATE KEY").encode() + KEYNOTE, False),
        (pem("RSA PRIVATE KEY").encode(), False),
        (b"", False),
        # A deck with a large picture still counts.
        (zip_bytes({"Index/Document.iwa": b"deck", "Data/photo.jpg": os.urandom(300_000)}), True),
        # A key compressed in an entry, under any name.
        (zip_bytes({"Index/Document.iwa": b"deck", "Data/notes.txt": PRIVATE_KEY.encode()}), False),
        # A key stored past the first 64 KB, after a padding entry.
        (
            zip_bytes(
                {"pad.bin": b"\0" * 70_000, "Data/x": pem("OPENSSH PRIVATE KEY").encode()},
                zipfile.ZIP_STORED,
            ),
            False,
        ),
        # A key between a ZIP signature and an empty archive's end record.
        (b"PK\x03\x04" + b"\0" * 66_000 + PRIVATE_KEY.encode() + zip_bytes({}), False),
        # A PuTTY key compressed in an entry.
        (
            zip_bytes({"Index/Document.iwa": b"deck", "k": b"PuTTY-User-Key-File-3: ssh-rsa\n"}),
            False,
        ),
    ],
    ids=[
        "zip",
        "zip-signature-then-pem",
        "zip-holding-pem",
        "pem-then-zip",
        "pem",
        "empty",
        "deck-with-picture",
        "compressed-key-entry",
        "key-past-64kb",
        "key-before-empty-archive",
        "compressed-putty-key",
    ],
)
def test_a_key_file_is_public_only_as_a_real_zip_with_no_key_anywhere_inside(
    tmp_path: Path, contents: bytes, public: bool
) -> None:
    path = tmp_path / "Quarterly review.key"
    path.write_bytes(contents)
    assert agent_credentials.public_by_contents(path) is public


def test_links_and_oversized_certificate_files_stay_hidden(tmp_path: Path) -> None:
    """Only a regular file read whole counts as public: a link to a certificate (whose
    target can change) and a bundle past PUBLIC_PEM_SIZE_LIMIT are still hidden."""
    own = (tmp_path / "Projects" / "own").resolve()
    other = (tmp_path / "Projects" / "other").resolve()
    own.mkdir(parents=True)
    other.mkdir(parents=True)
    target = tmp_path / "elsewhere" / "ca.pem"
    target.parent.mkdir()
    target.write_text(CERTIFICATE, encoding="utf-8")
    (other / "linked.pem").symlink_to(target)
    copies = agent_credentials.PUBLIC_PEM_SIZE_LIMIT // len(CERTIFICATE) + 1
    (other / "huge.pem").write_text(CERTIFICATE * copies, encoding="utf-8")

    found = agent_credentials.other_project_key_files([own, other], own=[own])

    assert other / "linked.pem" in found and target.resolve() in found
    assert other / "huge.pem" in found


def test_keynote_decks_in_documents_stay_visible_and_key_files_dont(tmp_path: Path) -> None:
    documents = Path.home() / "Documents"
    documents.mkdir()
    (documents / "Quarterly review.key").write_bytes(KEYNOTE)
    (documents / "server.key").write_text(pem("EC PRIVATE KEY"), encoding="utf-8")
    (documents / "ca.pem").write_text(CERTIFICATE, encoding="utf-8")

    found = agent_credentials.other_project_key_files([], own=[])

    home = documents.resolve()
    assert home / "Quarterly review.key" not in found
    assert home / "ca.pem" not in found
    assert home / "server.key" in found


def test_the_real_certificate_bundle_counts_as_public() -> None:
    """certifi's Mozilla bundle, a real file of about 140 certificates with comments."""
    certifi = pytest.importorskip("certifi")
    assert agent_credentials.public_by_contents(certifi.where())


def test_rem_holds_back_secrets_but_not_templates_public_keys_or_certificates(
    tmp_path: Path,
) -> None:
    """Rem's file guard (replies, the phone's file explorer and source control) and the
    phone lock follow the same split."""
    project = tmp_path / "project"
    write_files(project, {**VISIBLE, **HIDDEN, "certs/secret-ca.pem": CERTIFICATE})

    held = [name for name in VISIBLE if sensitive_path((project / name).resolve())]
    # Names with a secret word are held back from Rem's replies on purpose, though
    # sandboxed turns read them and a phone asking for one isn't locked.
    assert held == ["docs/api-keys.md"]
    assert not secret_file((project / "docs" / "api-keys.md").resolve())
    for name in (".env", ".env.local", "id_ed25519", "keys/server.key", "keys/bundle.pem"):
        assert sensitive_path((project / name).resolve()), name
        assert secret_file((project / name).resolve()), name
    # A name with a secret word stays held back whatever the file holds.
    assert sensitive_path((project / "certs" / "secret-ca.pem").resolve())
    # A paired phone asking for a public certificate isn't locked.
    assert not secret_file((project / "certs" / "ca.pem").resolve())
    assert not secret_file((project / ".env.tpl").resolve())


def test_profile_detection_never_looks_in_projects(tmp_path: Path) -> None:
    """Folders are hidden as browser profiles only in app-data and cache folders: a
    project or test fixture holding a profile's marker files keeps every file."""
    home = Path.home()
    fixture = home / "Projects" / "browser-tests" / "fixtures" / "profile"
    fixture.mkdir(parents=True)
    for name in ("Local State", "Cookies", "profiles.ini", "key4.db", "cookies.sqlite"):
        (fixture / name).write_text("synthetic", encoding="utf-8")
    app = home / ".config" / "some-app"
    app.mkdir(parents=True)
    (app / "settings.json").write_text("{}", encoding="utf-8")
    tool = home / ".cache" / "some-tool" / "profile"
    tool.mkdir(parents=True)
    (tool / "Local State").write_text("{}", encoding="utf-8")
    (tool / "Preferences").write_text("{}", encoding="utf-8")

    hidden = [Path(path) for path in agent_credentials.secret_paths()]

    assert not [path for path in hidden if path.is_relative_to(home / "Projects")]
    assert not [path for path in hidden if path.is_relative_to(app)]
    assert tool / "Local State" in hidden
    assert tool / "Preferences" not in hidden


def test_the_backend_warms_the_profile_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    """After warm_profile_walk the next walk asks no folder about its markers again, so
    the first turn's check costs a stamp per folder rather than a fresh walk."""
    monkeypatch.setattr(agent_credentials.sys, "platform", "linux")
    cache = Path.home() / ".cache"
    for name in ("one", "two"):
        (cache / "tool" / name).mkdir(parents=True)
    # The folders were made just now; pretend that was long ago, so they're remembered.
    real_time = agent_credentials.time.time_ns
    monkeypatch.setattr(agent_credentials.time, "time_ns", lambda: real_time() + 10**12)
    agent_credentials._folder_looks.clear()

    agent_credentials.warm_profile_walk().join(timeout=30)
    assert str(cache / "tool" / "one") in agent_credentials._folder_looks

    asked: list[str] = []
    present = agent_credentials._present

    def counted(path: str) -> bool:
        asked.append(path)
        return present(path)

    monkeypatch.setattr(agent_credentials, "_present", counted)
    agent_credentials.found_profiles()
    assert not [path for path in asked if Path(path).is_relative_to(cache)]
    assert os.path.isdir(cache)
