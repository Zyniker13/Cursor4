# jsonschema2020

A JSON Schema [draft 2020-12](https://json-schema.org/draft/2020-12/schema) validator.
The runtime is the Python 3.11+ standard library. This package does not wrap
or call the third-party `jsonschema` distribution.

## Use

```python
from jsonschema2020 import validate

result = validate({"name": "Ada"}, {"type": "object", "required": ["name"]})
result.ok          # True
result.errors      # []
```

`validate(instance, schema, *, registry=None, formats=False)` returns a `Result`
with `ok: bool` and `errors: list[Error]`. Each error has `keyword`,
`instance_path`, `schema_path`, and `message`. Paths are JSON Pointers.
`instance_path` is `""` at the root. `schema_path` is the pointer of the
failing keyword from the root of the schema resource that contains it (the
main schema, or a registry schema addressed by its canonical URI).

`registry` is a mapping of absolute schema URI to schema for `$ref` targets
that are not embedded in `schema`. A schema with no `$id` uses the base URI
`urn:jsonschema2020:root`, so fragment references such as `#/$defs/name` and
`#anchor` resolve. Relative references such as `other.json` only line up with
registry entries when the enclosing schema's `$id` makes the resolved URI
match the registry key.

```bash
python -m jsonschema2020 schema.json instance.json
python -m jsonschema2020 --formats schema.json instance.json
python -m jsonschema2020 --json schema.json instance.json
python -m jsonschema2020 --registry schemas.json schema.json instance.json
```

Exit `0` when the instance is valid, `1` when it is not, and `2` on usage
errors (missing files, invalid JSON, bad arguments). Human-readable errors go
to stderr. `--json` also writes `{"ok": ..., "errors": [...]}` to stdout.

## Supported keywords

Core: `$id`, `$schema`, `$ref`, `$defs`, `$anchor`, `type` (including an array
of types), `enum`, `const`.

Objects: `properties`, `required`, `additionalProperties` (boolean or schema),
`patternProperties`, `minProperties`, `maxProperties`, `propertyNames`,
`dependentRequired`, `dependentSchemas`, `unevaluatedProperties`.

Arrays: `prefixItems`, `items`, `contains`, `minContains`, `maxContains`,
`minItems`, `maxItems`, `uniqueItems`.

Strings: `minLength`, `maxLength`, `pattern`.

Numbers: `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`,
`multipleOf`. `exclusiveMinimum` and `exclusiveMaximum` are numbers, as in
draft 2020-12, not the boolean forms from draft-04.

Combinators: `allOf`, `anyOf`, `oneOf`, `not`.

Conditionals: `if`, `then`, `else`. The `if` schema chooses a branch and is
not itself a failure. `then` and `else` do nothing without `if`. Annotations
from an `if` subschema that succeeds are kept even when `then` and `else`
are absent.

`dependentSchemas` applies each subschema to the whole instance when that
property name is present. It does nothing for non-objects. It does not count
as `properties` for `additionalProperties`: a property introduced only inside
a dependent subschema is still additional.

`unevaluatedProperties` applies to object properties whose names were not
evaluated by `properties`, `patternProperties`, `additionalProperties`, or
`unevaluatedProperties`. Those annotations come from the same schema object
and from in-place applicators that validate that same instance (`$ref`,
`allOf`, `anyOf`, `oneOf`, `if` / `then` / `else`, and `dependentSchemas`).
Every successful `anyOf` branch contributes. `oneOf` contributes only when
exactly one branch succeeds. A subschema that fails publishes nothing.
Annotations do not cross between sibling branches, and they do not move from
a nested instance back to its parent. `not` collects annotations for keywords
inside it and does not publish them to its parent. A `$ref` target does not
see keywords written next to the `$ref`. `additionalProperties`, including
`true`, evaluates every property that `properties` and `patternProperties`
did not, so a sibling `unevaluatedProperties` then has nothing left to check.

`format` is an annotation unless `formats=True` (CLI `--formats`). The formats
that are then asserted are `date`, `date-time`, and `email`. Any other format
name is ignored. Unknown keywords are ignored, including annotation keywords
such as `title`, `description`, `default`, and `$comment`.

Boolean schemas work: `true` accepts every instance and `false` rejects every
instance.

`$schema` is accepted and stored only as an annotation. It is not fetched, and
it does not turn validation keywords on or off. `$vocabulary` is not
implemented, so a metaschema that omits the validation vocabulary does not
disable `type`, `minimum`, and the other keywords above.

In draft 2020-12, `$ref` is an applicator. Keywords next to `$ref` are
evaluated as well. `$anchor` creates a plain-name fragment on the schema
resource's canonical URI. `$id` (without a fragment) starts a schema resource
and becomes the base URI for references inside it, including `$id` values
nested further down.

A JSON Pointer is evaluated inside one schema resource. If the pointer would
step into a nested resource, an embedded schema with its own `$id`, the
reference does not resolve. Point at that resource with its canonical URI
instead. The specification allows this and warns that pointers which cross an
`$id` boundary are not reliable.

## Patterns

`pattern` and `patternProperties` use Python's `re.search`, so the expression
is not anchored unless you anchor it. That matches JSON Schema's unanchored
ECMAScript patterns for ordinary syntax (`^`, `$`, `.`, character classes,
greedy quantifiers, alternation, groups).

Python's `re` is not ECMAScript. The gaps that matter in practice:

- Unicode property escapes (`\p{...}`, `\P{...}`) are not supported. A string
  that is checked against such a pattern produces a `pattern` or
  `patternProperties` error.
- `\d`, `\w`, and `\s` follow Python's Unicode definitions for strings.
  ECMAScript, without the unicode flag, treats them as ASCII.
- Lookbehind must be fixed width. `\u{1F600}` code-point escapes and other
  ECMAScript-only escapes are not recognized.
- `$` can match just before a final newline, which is not always what an
  ECMAScript engine does.

## Formats

With `formats=True`:

- `date` is an RFC 3339 full-date (`YYYY-MM-DD`), including leap days. It is
  not the rest of ISO 8601 (no week dates, no basic `YYYYMMDD`).
- `date-time` is an RFC 3339 date-time. `T` and `Z` are case-insensitive, a
  fractional second needs at least one digit, and a leap second is accepted
  only when the UTC clock reads 23:59:60. RFC 9557 time-zone suffixes are not
  accepted.
- `email` is a practical ASCII [RFC 5321](https://www.rfc-editor.org/rfc/rfc5321)
  mailbox: a dot-atom or quoted-string local part, and a domain name or an
  IPv4/IPv6 address literal. It rejects comments, folding whitespace, and
  non-ASCII addresses. It is not a full RFC 5322 parser.

These checks run only for strings. Non-strings ignore `format`.

## Cycles and limits

A schema that refers to itself through the shape of the instance is fine:

```json
{"type": "object", "properties": {"child": {"$ref": "#"}}}
```

If evaluation returns to the same schema object at the same instance location,
that is a cyclic `$ref` and the result is an error whose `keyword` is `$ref`.
The failure takes part in `allOf`, `anyOf`, `oneOf`, and `not` like any other
failure. Evaluation also stops after 256 nested schema applications
(`keyword` `evaluation`) so a cycle the stack check does not recognize cannot
recurse without bound.

## Not enforced

If one of these keywords appears, it is ignored. It does not accept or reject
the instance:

- `unevaluatedItems`
- `$dynamicRef`
- `$dynamicAnchor`
- `contentMediaType`
- `contentEncoding`
- `contentSchema`

`dependentRequired`, `dependentSchemas`, and `unevaluatedProperties` are
implemented. Draft-04 `additionalItems`, tuple-form `items`, boolean
`exclusiveMinimum` / `exclusiveMaximum`, and the legacy `dependencies`
keyword are not this dialect and are not applied.

## Tests

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

`tests/vendor/` holds cases from the [JSON Schema Test Suite](https://github.com/json-schema-org/JSON-Schema-Test-Suite)
commit `e2a68a15cd490750fd6b95e604e4054d7d978d1f`, limited to keywords this
package implements. The runner keeps cases whose `compatibility` includes
draft 2020-12. Older drafts in those files are not executed.

Official cases that are 2020-12 compatible and are still skipped:

- Patterns that use Unicode property escapes (`\p{...}` / `\P{...}`) in
  `pattern.json` and `patternProperties.json`, because Python's `re` cannot
  evaluate them.
- `vocabulary.json` case "schema that uses custom metaschema with no validation
  vocabulary". `$vocabulary` is not implemented, so `minimum` would still be
  enforced. The companion case that only adds an unrecognized optional
  vocabulary is executed.
- `unevaluatedProperties.json` cases that use `$dynamicRef`. Dynamic references
  are not implemented.

`ref.json` case "ref creates new scope when adjacent to keywords" is executed.
`unevaluatedProperties` in the `$ref` target does not see `properties` written
next to the `$ref`. `not.json` case "collect annotations inside a 'not', even
if collection is disabled" is executed too: `unevaluatedProperties` inside
`not` still sees annotations collected there.

These files are not vendored:

- `unevaluatedItems.json` and `dynamicRef.json`, because those keywords are
  not enforced.
- `recursiveRef.json` and the `*-legacy.json` files, plus `disallow.json` and
  `extends.json`, because they cover drafts other than 2020-12.
- Format files other than `date`, `date-time`, `email`, and unknown format
  (`hostname`, `uri`, `uuid`, `ipv4`, `ipv6`, and the rest). Those formats are
  not asserted.
- `optional/` and `proposals/`, including the optional ECMAScript regex cases
  that depend on the gaps above.

`content.json` is vendored. `contentMediaType`, `contentEncoding`, and
`contentSchema` are ignored, and those cases expect the instance to stay valid.

## License

MIT. See [LICENSE](LICENSE).
