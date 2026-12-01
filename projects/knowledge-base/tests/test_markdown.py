"""The Markdown subset renders the supported constructs and escapes the rest."""

from __future__ import annotations

from knowledge_base.markdown import WikiLink, parse_note, render_markdown


def _link(node: WikiLink) -> str:
    assert node.target == "Other"
    assert node.display == "alias"
    return '<a href="Other.html">alias</a>'


def test_subset_renders_supported_blocks_and_escapes_html() -> None:
    text = "\n".join(
        [
            "# Title",
            "",
            "Hello *world* and **bold**.",
            "",
            "- alpha",
            "- `a < b`",
            "",
            "```py",
            "x < 1",
            "```",
            "",
            "See [docs](https://example.com) and [[Other|alias]].",
            "",
            "<script>alert(1)</script>",
        ]
    )
    assert render_markdown(text, _link) == "\n".join(
        [
            "<h1>Title</h1>",
            "<p>Hello <em>world</em> and <strong>bold</strong>.</p>",
            "<ul><li>alpha</li><li><code>a &lt; b</code></li></ul>",
            '<pre><code class="language-py">x &lt; 1</code></pre>',
            '<p>See <a href="https://example.com">docs</a> and <a href="Other.html">alias</a>.</p>',
            "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>",
        ]
    )


def test_underscore_emphasis_keeps_snake_case() -> None:
    html = render_markdown("snake_case and _em_ and __strong__.")
    assert "snake_case" in html
    assert "<em>em</em>" in html
    assert "<strong>strong</strong>" in html
    assert "<em>case</em>" not in html


def test_code_and_embeds_do_not_become_links() -> None:
    text = "See `[[Not]]` and ![[Cat]] plus ![alt](cat.png)."
    html = render_markdown(text)
    assert "<code>[[Not]]</code>" in html
    assert "![[Cat]]" in html
    assert "![alt](cat.png)" in html
    assert "<img" not in html
    assert "<a " not in html
    title, links = parse_note(text, "Stem")
    assert title == "Stem"
    assert links == []


def test_title_and_links_skip_fenced_code() -> None:
    text = "```\n# Not a title\n[[Ghost]]\n```\n\n## Actual\n\n- [[Beta|b]]\n"
    title, links = parse_note(text, "stem")
    assert title == "Actual"
    assert links == [("Beta", "b")]


def test_heading_wikilink_contributes_title_text_and_a_link() -> None:
    title, links = parse_note("# See [[Beta|b]]\n", "stem")
    assert title == "See b"
    assert links == [("Beta", "b")]
