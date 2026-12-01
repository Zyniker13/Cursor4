# openapi-diff

Compare two [OpenAPI](https://spec.openapis.org/oas/) 3.0 or 3.1 documents and report breaking changes. Documents may be JSON or YAML. The comparison is implemented in this package.

```bash
python -m openapi_diff old.yaml new.yaml
```

The command prints a JSON array of findings. Each finding has this shape:

```json
{
  "rule": "path-removed",
  "location": "/pets",
  "detail": "path removed",
  "breaking": true
}
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The documents were read and no finding is breaking. |
| 1 | The documents were read and at least one finding is breaking. The JSON array is still written to stdout. |
| 2 | Usage error, unreadable file, invalid JSON or YAML, or a document that is not OpenAPI 3.x. The message is written to stderr. |

## Install

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

Runtime dependency: [PyYAML](https://pyyaml.org/). JSON uses the standard library.

## Library

```python
from openapi_diff import diff_paths, exit_code_for

findings = diff_paths("old.yaml", "new.yaml")
raise SystemExit(exit_code_for(findings))
```

`diff_documents(old, new)` accepts two already-parsed mappings. `load_spec(path)` reads one file and rejects documents that are not OpenAPI 3.x.

## What is compared

Existing paths and operations are compared. A path or operation that exists only in the new document is reported as an addition and is not also scanned for breaking rules, because current clients do not call it. Removing a path reports `path-removed` only (not one `operation-removed` per method).

Request parameters on the path item and the operation are merged by `(in, name)`. An operation parameter overrides a path-level parameter with the same identity. Header names are matched case-insensitively. Path parameters are treated as required even when `required` is omitted.

On a parameter that exists on both sides, `style` and `explode` are compared after OpenAPI defaults. Query and cookie parameters default to `style: form` and `explode: true`. Path and header parameters default to `style: simple` and `explode: false`. Any other style defaults `explode` to false. Writing those defaults explicitly is not a change. `allowReserved` is not compared.

A callback key removed from an operation that still exists is breaking. Added callback keys, callback expressions, and the operations inside a callback are not compared. Webhooks are not compared.

Global `security` applies to an operation unless that operation sets `security` itself. An empty array means anonymous access and overrides a global requirement. A change is breaking when a client that could call the old operation can be rejected by the new requirements: optional to required, an OR alternative removed, a scheme added to an AND requirement, or a scope added. Adding another OR alternative is not breaking.

JSON request and success (2xx, including `2XX`) response schemas are walked for properties, `required`, `enum`, and `type`. Nested objects and `items` are included. `allOf` is merged (properties and `required` union, `type` and `enum` intersect) after local refs are resolved. Error responses are still checked for type narrowing and removed enum values. Property add/remove is reported only for success responses.

`number` allows integers. `integer` to `number` is widening and is not `type-narrowed`. `string` to `integer`, `number` to `integer`, and dropping a member of a type array (including `null` / OpenAPI 3.0 `nullable`) are `type-narrowed`. Adding enum values is not `type-narrowed`. Removing an enum value is `enum-value-removed` on request and response schemas. Introducing an enum on a request schema that had none is also `enum-value-removed` (`enum constraint added`). Introducing one on a response, or deleting an enum constraint, is not reported.

Descriptions are compared on `info`, path items, operations, parameters, request bodies, responses, and JSON schemas. A description-only change produces no breaking finding.

### Locations

| Place | Example |
| --- | --- |
| Path | `/pets` |
| Operation, its description, or its security | `GET /pets` |
| Global security | `security` |
| Info description | `info` |
| Parameter | `GET /pets query.limit` |
| Parameter `style` or `explode` | `GET /pets query.limit` |
| Callback | `POST /pets callback.onPet` |
| Response | `GET /pets 404` |
| Response property | `GET /pets 200 tags[].name` |
| Request body description | `POST /pets request` |
| Request content type | `POST /pets request application/xml` |
| Request property | `POST /pets request application/json address.zip` |

Media type parameters and letter case are ignored when identifying a content type, so `application/json; charset=utf-8` is the same type as `application/json`. Removing a request body content type is breaking for every media type. Schemas are still walked only for JSON. Response content types are not compared on their own.

## Rules

### Breaking

| Rule | Meaning |
| --- | --- |
| `path-removed` | A path key was removed. |
| `operation-removed` | An HTTP method was removed from a path that still exists. |
| `callback-removed` | A callback key disappeared from an operation that still exists. |
| `parameter-required-added` | A query, header, path, or cookie parameter became required, or a new required parameter appeared. |
| `parameter-style-changed` | `style` or `explode` changed on a parameter that already existed. OpenAPI defaults apply, so writing the default explicitly is not a change. |
| `response-removed` | A documented response key (status code, range, or `default`) disappeared. |
| `request-property-required-added` | A JSON request schema gained a required property, including a new required field and nested required fields under it. |
| `request-content-type-removed` | A request body content type that existed was removed. Media type parameters and letter case do not make a different type. |
| `response-property-removed` | A property disappeared from a success (2xx) response JSON schema. |
| `type-narrowed` | A JSON schema type changed to a narrower type, including an incompatible replacement such as string to integer and dropping a type from a type array. |
| `enum-value-removed` | An enum value was removed, or a request schema gained an enum constraint it did not have. |
| `security-requirement-added` | An operation's effective security became more restrictive, or global security became non-empty when it was empty or absent. |

### Non-breaking

| Rule | Meaning |
| --- | --- |
| `path-added` | A path key was added. |
| `operation-added` | An HTTP method was added to a path. |
| `response-property-added` | A property was added to a success response JSON schema. |
| `description-changed` | A description string was added, removed, or edited. |

## `$ref`

Local fragments (`#/components/schemas/Pet`, `#/components/parameters/...`, `#/components/requestBodies/...`, `#/components/responses/...`, `#/paths/~1pets`, and other JSON Pointers in the same document) are resolved before parameters, request bodies, responses, and schemas are compared. `~1` and `~0` are decoded.

Remote refs (`https://...`, `other.yaml#/...`) are not fetched. A cycle (a fragment already on the resolution stack) is detected and not expanded again. Dangling local refs are not treated as empty objects. When either side of a schema pair cannot be resolved, that pair is skipped so the diff does not invent property removals. The same skip applies to a circular path item. An unresolved request body is skipped the same way, so its content types are not invented.

## Deferred

These are intentionally not diffed:

- parameter `allowReserved` changes
- `discriminator`
- callback expressions, payloads, and operations inside a callback
- webhooks
- header schema deep-compare beyond required-ness (request header parameters are still checked for `required`; response header objects are not compared)
- schemas of content types other than JSON

## Limitations

- `oneOf`, `anyOf`, and `not` are not compared. Only `allOf` is merged.
- `readOnly` and `writeOnly` are not treated specially.
- Adding enum values is not reported, including on responses where a new value can break strict clients. Removing an enum constraint entirely is not reported.
- Type widening, such as `integer` to `number`, is not reported. A type is compared only when both schemas have a known type (explicit `type` / `nullable`, or inferred from `properties`, `required`, or `items`).
- A JSON schema that disappears is compared as an empty schema. Object properties are reported removed. A bare type with no properties is not reported as `type-narrowed`.
- Security scheme objects under `components.securitySchemes` are not compared, only the requirements applied globally or on an operation.
- Sibling keywords next to `$ref` override the target's same keys (OpenAPI 3.1). They are not deep-merged.

## Tests

```bash
.venv/bin/pytest
```

Fixtures live in `tests/fixtures/<rule>/` with `old.yaml` and `new.yaml`. One pair covers each rule, including a description-only pair whose library exit code is 0. Request and response fixtures resolve `#/components/schemas/...`. Tests do not use the network.

## License

[MIT](LICENSE)
