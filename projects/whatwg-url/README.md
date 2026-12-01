# whatwg-url

A Python implementation of the [WHATWG URL Standard](https://url.spec.whatwg.org/) basic URL parser, URL serializer, setters, and origin serialization.

The parser is the WHATWG basic URL parser state machine. `idna` is used for UTS #46 mapping, bidi checks, and context-joiner checks. Punycode uses the Python codec.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Python 3.11 or newer is required.

## Test

From this directory:

```bash
.venv/bin/pytest
```

The web-platform-tests fixtures under `tests/wpt/` are vendored, so the suite runs offline.

## v1 contract

```python
from whatwg_url import URL, URLParseError, parse

url = parse("https://example.com/a/../b?q=1#h")
url = parse("../c", "https://example.com/a/b")
```

`parse(input: str, base: str | None = None) -> URL` runs the basic URL parser. A relative input is resolved against `base`. Input that the standard says must fail raises `URLParseError`. A base that itself fails to parse also raises `URLParseError`.

`URL` exposes the standard getters and setters:

| Attribute | Meaning |
| --- | --- |
| `href` | URL serializer output |
| `protocol` | scheme plus `:` |
| `username`, `password` | percent-encoded userinfo |
| `host` | host plus `:` and port when the port is not the scheme default |
| `hostname` | serialized host |
| `port` | port digits, or `""` when the port is null |
| `pathname` | path serializer output |
| `search` | `?` plus query, or `""` when the query is null or empty |
| `hash` | `#` plus fragment, or `""` when the fragment is null or empty |
| `origin` | HTML origin serialization (`"null"` for an opaque origin) |

`search_params` is `URLSearchParams.toString()` for the query (`application/x-www-form-urlencoded`).

Assigning to an attribute runs the corresponding URL Standard setter:

| Attribute | Setter |
| --- | --- |
| `href` | Replaces the URL. `URLParseError` if the new value fails to parse. |
| `protocol` | Basic URL parse of the value followed by `:`, with scheme start as the state override. |
| `username`, `password` | UTF-8 percent-encode with the userinfo set. No-op when the URL cannot have a username, password, or port. |
| `host` | Basic URL parse in host state. No-op when the path is opaque. |
| `hostname` | Basic URL parse in hostname state. No-op when the path is opaque. |
| `port` | The empty string clears the port. Otherwise, basic URL parse in port state. No-op when the URL cannot have a port. |
| `pathname` | Empties the path, then basic URL parse in path start state. No-op when the path is opaque. |
| `search` | The empty string clears the query. Otherwise, one leading `?` is removed and the rest is parsed in query state. |
| `hash` | The empty string clears the fragment. Otherwise, one leading `#` is removed and the rest is parsed in fragment state. |

A state-override parse updates the URL record in place. Input that fails before any write leaves the URL unchanged. A host value whose port cannot be parsed still keeps the new host.

The parser covers special schemes (`ftp`, `file`, `http`, `https`, `ws`, `wss`) and non-special schemes, percent-encoding sets, IPv4, IPv6, opaque hosts, and domain ToASCII (CheckHyphens false, CheckBidi true, CheckJoiners true, UseSTD3ASCIIRules false, VerifyDnsLength false).

### Command line

```bash
python -m whatwg_url 'https://example.com/a' 
python -m whatwg_url '../x' 'https://example.com/a/b'
```

Prints JSON with `href`, `origin`, `protocol`, `username`, `password`, `host`, `hostname`, `port`, `pathname`, `search`, and `hash`. A parse failure prints `URLParseError:` on stderr and exits 1. The console script name is `whatwg-url`.

## Deferred

Every case in these vendored files is executed:

- `tests/wpt/urltestdata.json` — 915 parser cases (640 successes and 275 expected failures)
- `tests/wpt/urltestdata-javascript-only.json` — 3 lone-surrogate inputs
- `tests/wpt/toascii.json` — 87 domain ToASCII cases, compared with `domain_to_ascii(..., be_strict=False)`
- `tests/wpt/setters_tests.json` — 284 setter cases for `protocol`, `username`, `password`, `host`, `hostname`, `port`, `pathname`, `search`, `hash`, and `href`

The UTF-8 column of `tests/wpt/percent-encoding.json` is tested. The other encoding columns are not executed.

### Non-UTF-8 percent-encoding (9 cases)

Reason: the URL parser's encoding argument is the HTML legacy encoding used when a document is not UTF-8. v1 always UTF-8 percent-encodes. Each row below is one input/encoding pair from `percent-encoding.json` whose expected output is not asserted.

- input '†', encoding `big5`, expected '%26%238224%3B'
- input '†', encoding `euc-kr`, expected '%A2%D3'
- input '†', encoding `windows-1252`, expected '%86'
- input '\x0eA', encoding `big5`, expected '%0EA'
- input '\x0eA', encoding `iso-2022-jp`, expected '%26%2365533%3BA'
- input '‾\\', encoding `iso-2022-jp`, expected '%1B(J~%1B(B\\'
- input '\ue5e5', encoding `gb18030`, expected '%26%2358853%3B'
- input '−', encoding `shift_jis`, expected '%81|'
- input '¢', encoding `iso-8859-2`, expected '%26%23162%3B'
