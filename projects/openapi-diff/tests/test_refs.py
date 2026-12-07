"""JSON Pointer and local reference behavior."""

from openapi_diff.refs import resolve_pointer


def test_pointer_decodes_escapes_and_indexes() -> None:
    document = {"a/b": {"c~d": {"e": 1}}, "list": ["x", "y"]}
    assert resolve_pointer(document, "/a~1b/c~0d/e") == 1
    assert resolve_pointer(document, "#/list/1") == "y"
    assert resolve_pointer(document, "#") is document
    assert resolve_pointer(document, "") is document
    assert resolve_pointer(document, "/missing") is None
    assert resolve_pointer(document, "#/list/9") is None
