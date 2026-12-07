"""The vendored public-suffix snapshot used for DMARC organizational domains."""

from pathlib import Path

from mailauth.publicsuffix import public_suffix, registrable_domain

SNAPSHOT = Path(__file__).resolve().parents[1] / "mailauth" / "public_suffixes.dat"


def _rules() -> set[str]:
    rules: set[str] = set()
    for raw in SNAPSHOT.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        rules.add(line)
    return rules


def test_snapshot_lists_the_required_suffixes() -> None:
    assert _rules() == {"*", "com", "org", "net", "co.uk", "com.au"}


def test_public_suffix_and_registrable_domain() -> None:
    assert public_suffix("mail.example.com") == "com"
    assert registrable_domain("mail.example.com") == "example.com"
    assert public_suffix("Example.ORG.") == "org"
    assert registrable_domain("a.b.example.net") == "example.net"
    assert public_suffix("example.co.uk") == "co.uk"
    assert registrable_domain("example.co.uk") == "example.co.uk"
    assert registrable_domain("mail.example.co.uk") == "example.co.uk"
    assert public_suffix("a.b.example.com.au") == "com.au"
    assert registrable_domain("a.b.example.com.au") == "example.com.au"
    assert public_suffix("co.uk") == "co.uk"
    assert registrable_domain("co.uk") is None
    assert public_suffix("com") == "com"
    assert registrable_domain("com") is None
    assert public_suffix("mail.example.invalid") == "invalid"
    assert registrable_domain("mail.example.invalid") == "example.invalid"
    assert public_suffix("") == ""
    assert registrable_domain("") is None
    assert public_suffix("foo.github.io") == "io"
    assert registrable_domain("foo.github.io") == "github.io"
