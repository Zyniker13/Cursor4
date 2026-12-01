"""URI resolution against urllib for HTTP and against the schema cases that urllib drops."""

from urllib.parse import urljoin

from jsonschema2020.pointer import pointer_tokens
from jsonschema2020.uri import resolve_uri, without_fragment

_HTTP_CASES = [
    ("http://example.com/a/b", "c"),
    ("http://example.com/a/b", "../c"),
    ("http://example.com/a/b/", "../c"),
    ("http://example.com/a/b", "./c"),
    ("http://example.com/a/b", "/c"),
    ("http://example.com/a/b?x=1", "c"),
    ("http://example.com/a/b?x=1", "?y=2"),
    ("http://example.com/a/b?x=1#f", "c"),
    ("http://example.com/a/b", "#/frag"),
    ("http://example.com/a/b", "http://other.example/z"),
    ("https://example.com/ref-and-id1/base.json", "int.json"),
    ("https://example.com/ref-and-id1/base.json", "/ref-and-id1-int.json"),
    ("https://example.com/ref-and-id3/nested/foo.json", "./bar.json"),
    ("http://example.com/ref/absref.json", "/absref/foobar.json"),
    ("http://localhost:1234/some-id", "nested/foo-ref-string.json"),
    ("http://localhost:1234/", "baseUriChange/"),
    ("http://localhost:1234/baseUriChange/", "folderInteger.json"),
    ("http://localhost:1234/scope_change_defs1.json", "baseUriChangeFolder/"),
    ("http://example.com", "a"),
    ("http://example.com/", "a"),
    ("http://example.com/a/b/c", "../../../g"),
]


def test_http_resolution_matches_urljoin():
    for base, ref in _HTTP_CASES:
        assert resolve_uri(base, ref) == urljoin(base, ref)


def test_non_http_and_file_resolution():
    urn = "urn:uuid:deadbeef-1234-00ff-ff00-4321feebdaed"
    assert resolve_uri(urn, "#/$defs/bar") == urn + "#/$defs/bar"
    assert without_fragment(resolve_uri(urn, "#/$defs/bar")) == urn
    query_urn = "urn:example:foo-bar-baz-qux?+CCResolve:cc=uk"
    assert resolve_uri(query_urn, "#/$defs/bar") == query_urn + "#/$defs/bar"
    tag = "tag:foo.example,2025:bar/baz"
    assert resolve_uri(tag, tag) == tag
    assert resolve_uri("foo:bar/baz", "foo:bar/baz") == "foo:bar/baz"
    file_uri = "file:///folder/file.json"
    assert resolve_uri(file_uri, "#/$defs/foo") == file_uri + "#/$defs/foo"
    windows = "file:///c:/folder/file.json"
    assert without_fragment(resolve_uri(windows, "#/$defs/foo")) == windows
    assert (
        resolve_uri("http://localhost:1234/foobar", "child1#my_anchor")
        == "http://localhost:1234/child1#my_anchor"
    )


def test_pointer_decoding():
    assert pointer_tokens("/$defs/tilde~0field") == ["$defs", "tilde~field"]
    assert pointer_tokens("/$defs/slash~1field") == ["$defs", "slash/field"]
    assert pointer_tokens("/$defs/percent%25field") == ["$defs", "percent%field"]
    assert pointer_tokens("/$defs/foo%22bar") == ["$defs", 'foo"bar']
    assert pointer_tokens("/$defs//$defs/") == ["$defs", "", "$defs", ""]
