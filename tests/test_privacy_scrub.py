"""Generic privacy gate: no personal emails, machine paths, IP addresses, or key-shaped strings."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOOTER = (
    "part of Drumlin Commons · installs and custom builds: "
    "[drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)"
)
EMAIL = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@([\w-]+(?:\.[\w-]+)+)")
ALLOWED_EMAIL_DOMAINS = {"users.noreply.github.com", "noreply.github.com", "example.com", "example.org"}
MACHINE_PATH = re.compile(r"/(?:Users|home)/", re.IGNORECASE)
IPV4 = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")
KEY_SHAPES = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def violations(label, contents):
    try:
        lines = contents.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return [f"{label}: file is not UTF-8 for privacy inspection"]
    findings = []
    for number, line in enumerate(lines, 1):
        for match in EMAIL.finditer(line):
            if match.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                findings.append(f"{label}:{number}: email address")
        if MACHINE_PATH.search(line):
            findings.append(f"{label}:{number}: machine path")
        if IPV4.search(line):
            findings.append(f"{label}:{number}: IPv4 address")
        if any(shape.search(line) for shape in KEY_SHAPES):
            findings.append(f"{label}:{number}: key-shaped string")
    return findings


def git_paths(*args):
    result = subprocess.check_output(["git", *args, "-z"], cwd=ROOT)
    return set(result.decode().split("\0")) - {""}


def test_public_files_have_no_private_identifiers():
    failures = []
    tracked = git_paths("ls-files", "--cached")
    for name in sorted(tracked | git_paths("ls-files", "--others", "--exclude-standard")):
        path = ROOT / name
        failures.extend(violations(f"filename {name}", name.encode()))
        if path.is_symlink():
            failures.append(f"{name}: symbolic link cannot be inspected as public content")
        elif path.is_file():
            failures.extend(violations(name, path.read_bytes()))
    assert not failures, "\n".join(failures)


def test_readme_ends_with_the_single_footer():
    lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    assert lines[-1] == FOOTER
    assert lines.count(FOOTER) == 1


def test_rules_reject_private_shapes_and_allow_placeholders():
    at = chr(64)
    assert violations("x", ("dev" + at + "company.test").encode())
    assert not violations("x", ("Sri <1" + at + "users.noreply.github.com>").encode())
    assert not violations("x", ("you" + at + "example.com").encode())
    assert violations("x", ("/" + "Users" + "/someone/notes").encode())
    assert violations("x", ("/" + "home" + "/someone/notes").encode())
    assert violations("x", ("host " + ".".join(["10", "1", "2", "3"])).encode())
    assert not violations("x", ("version 1.2.3 and " + ".".join(["300", "1", "1", "1"])).encode())
    assert violations("x", ("sk" + "-" + "a" * 24).encode())
    assert violations("x", ("AKIA" + "A" * 16).encode())
    assert violations("x", ("-----BEGIN " + "PRIVATE KEY-----").encode())
    assert violations("x", b"\xff\xfe")