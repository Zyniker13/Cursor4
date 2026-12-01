"""Package URL encoding for the four supported ecosystems."""

from lockfile_sbom.purl import cargo_purl, golang_purl, normalize_pypi_name, npm_purl, pypi_purl


def test_npm_scoped_and_unscoped() -> None:
    assert npm_purl("leftpad", "1.2.0") == "pkg:npm/leftpad@1.2.0"
    assert npm_purl("@demo/kit", "0.1.0") == "pkg:npm/%40demo/kit@0.1.0"


def test_cargo_purl() -> None:
    assert cargo_purl("serde", "1.0.152") == "pkg:cargo/serde@1.0.152"


def test_golang_preserves_case_and_encodes_plus() -> None:
    assert golang_purl("github.com/demo/MixedCase", "v1.0.0") == (
        "pkg:golang/github.com/demo/MixedCase@v1.0.0"
    )
    assert golang_purl("gopkg.in/yaml.v2", "v2.4.0+incompatible") == (
        "pkg:golang/gopkg.in/yaml.v2@v2.4.0%2Bincompatible"
    )


def test_pypi_normalization() -> None:
    assert normalize_pypi_name("Foo_Bar") == "foo-bar"
    assert normalize_pypi_name("zope.interface") == "zope-interface"
    assert pypi_purl("Foo_Bar", "1.2.3") == "pkg:pypi/foo-bar@1.2.3"
