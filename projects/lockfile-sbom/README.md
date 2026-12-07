# lockfile-sbom

`lockfile-sbom` reads a lockfile and writes a [CycloneDX](https://cyclonedx.org/) 1.6 JSON SBOM. Parsers and the CycloneDX document are implemented in this package. It does not shell out to cdxgen, syft, or another SBOM tool.

Supported inputs:

| File | What is recorded |
| --- | --- |
| `package-lock.json` v2 and v3, and `npm-shrinkwrap.json` | packages map: name, version, integrity, dependency edges |
| `pnpm-lock.yaml` and `pnpm-lock.yml`, lockfileVersion 6 or 9 | package name, version, `resolution.integrity`, dependency edges |
| `Cargo.lock` | `[[package]]` name, version, checksum, dependency edges |
| `go.sum` | module path, version, `h1` hash. No edges |
| `poetry.lock` | `[[package]]` name and version. No edges |
| `requirements.txt` (also `requirements-*.txt`, `requirements_*.txt`, `*-requirements.txt`, `*_requirements.txt`) | lines pinned with `==` or `===`. No edges |

Python 3.11 or newer. Runtime dependencies are the standard library (`json`, `tomllib`) and [PyYAML](https://pyyaml.org/), which the pnpm parser uses.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## CLI

```bash
.venv/bin/python -m lockfile_sbom path/to/package-lock.json -o sbom.json
.venv/bin/python -m lockfile_sbom path/to/pnpm-lock.yaml -o sbom.json
.venv/bin/python -m lockfile_sbom path/to/Cargo.lock -o sbom.json
.venv/bin/python -m lockfile_sbom path/to/go.sum -o sbom.json
.venv/bin/python -m lockfile_sbom path/to/poetry.lock -o sbom.json
.venv/bin/python -m lockfile_sbom path/to/requirements.txt -o sbom.json
```

The module entry point is `python -m lockfile_sbom`. `-o` writes the document. Omit `-o` (or pass `-o -`) to write it to stdout. The same entry point is installed as `lockfile-sbom`.

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | The SBOM was written. Warnings may still be printed. |
| 1 | The file is missing, unreadable, not a supported lockfile, or its contents are invalid. |
| 2 | Usage error, or the output directory does not exist. |

`--format npm|pnpm|cargo|go.sum|poetry|requirements` overrides detection. By default the filename wins (`package-lock.json`, `npm-shrinkwrap.json`, `pnpm-lock.yaml`, `pnpm-lock.yml`, `Cargo.lock`, `go.sum`, `poetry.lock`, `requirements.txt` and the requirements names above). For any other name the tool sniffs an npm lockfile (`lockfileVersion` in JSON), a pnpm lockfile (`lockfileVersion` 6 or 9), a Poetry lockfile (`[[package]]` plus `lock-version` or `content-hash`), a Cargo `[[package]]` table, or go.sum lines. Requirements are **not** guessed from arbitrary filenames, because a `name==version` line is too easy to match by accident.

These filenames are recognized as deferred ecosystems and exit 1 instead of being sniffed: `uv.lock`, `pom.xml`, `build.gradle`, `build.gradle.kts`.

### Library

```python
from lockfile_sbom import generate

result = generate("package-lock.json")
result.document   # CycloneDX 1.6 dict
result.warnings   # human-readable notes; also printed by the CLI
```

`generate(..., serial_number="urn:uuid:...")` sets `serialNumber`. The UUID must be lowercase. The CLI always uses a new UUID, so two runs of the same lockfile differ in that field. Component order and dependency refs are sorted by purl / bom-ref.

## Document

Every document has:

- `bomFormat`: `CycloneDX`
- `specVersion`: `1.6`
- `serialNumber`: `urn:uuid:` plus a lowercase UUID
- `version`: `1` (the document revision, not the spec version)
- `metadata.component`: the root package when the lockfile names one, otherwise a generic application component `{ "type": "application", "name": "application", "bom-ref": "application" }`
- `components[]`: third-party packages with `type` `library`, `name`, `version`, `purl`, `bom-ref` (the purl), and `hashes` when the lockfile has a hash this tool can map

`dependencies` is present for npm, Cargo, and pnpm, including a leaf entry with `"dependsOn": []`. CycloneDX says components with no dependencies are still declared in the graph. `go.sum`, `poetry.lock`, and `requirements.txt` do not record edges this tool emits, so the key is omitted. That means "edges unknown", not "this package has no dependencies". Poetry stores dependency constraints, which are not resolved package edges.

### Root selection

- **npm.** `packages[""]`, falling back to the top-level `name` / `version`. The purl is `pkg:npm/<name>@<version>`.
- **pnpm.** The lockfile does not name the root package, so the root is the generic application component. It depends on the direct dependencies of every importer (`dependencies`, `devDependencies`, `optionalDependencies`, and `peerDependencies`). A single-project v6 file stores those maps at the top level; that is the `.` importer.
- **Cargo.** The only package without a `source` (a path or workspace member). If several local packages exist, the one that nothing else depends on is the root. A virtual workspace with several such packages uses the generic application component, which depends on those local roots. Every other package is a library component.
- **go.sum, poetry.lock, and requirements.txt.** Always the generic application component. `go.sum` does not contain the main module path (`go.mod` does). Poetry's root project is described in `pyproject.toml`. A requirements file does not name the application.

### purls

| Ecosystem | purl |
| --- | --- |
| npm, including pnpm | `pkg:npm/leftpad@1.2.0`, scoped `pkg:npm/%40demo/kit@0.1.0` |
| Cargo | `pkg:cargo/alpha@1.0.0` |
| Go | `pkg:golang/github.com/demo/alpha@v1.2.3`. `+` is `%2B`, so `v2.0.0+incompatible` becomes `v2.0.0%2Bincompatible`. Module path case is preserved. |
| PyPI, including Poetry | `pkg:pypi/flask@3.0.2` using the [PEP 503](https://peps.python.org/pep-0503/) name (lowercase, runs of `-`, `_`, and `.` collapsed to `-`) |

The same purl is one component. An npm alias path that installs the same name and version does not create a second component. A nested `node_modules` copy or a second Cargo `[[package]]` with a different version does. Two Cargo packages that share a name and version but come from different `source`s get a `?source=` qualifier so the purls stay distinct. pnpm peer-dependency suffixes, such as `name@version(react@18.2.0)`, are the same component as `name@version`.

### Dependency edges

**npm.** Edges come from `dependencies`, `devDependencies`, `optionalDependencies`, `peerDependencies`, and `bundledDependencies` on each packages-map entry. The legacy top-level `dependencies` tree in a v2 lockfile is ignored. A dependency name is resolved by walking from that package toward the root, the way Node searches `node_modules/<name>`. `link: true` entries (workspace links) forward to the `resolved` path and are not components. A dependency that is not installed is omitted. Missing required and non-optional peer dependencies produce a warning. Missing `optionalDependencies` and optional peers do not.

**pnpm.** Version 6 reads edges from `dependencies` and `optionalDependencies` on each `packages` entry. Version 9 reads those fields from `snapshots` (the `packages` map holds the name, version, and integrity). A dependency value is a concrete version, optionally followed by a peer suffix in parentheses. A value that is itself a package id (`/left-pad@1.2.0` or `left-pad@1.2.0`) points at that package, which is how aliases are recorded. `link:`, `file:`, and `workspace:` versions are local paths and are not edges. A missing required dependency produces a warning. A missing `optionalDependencies` entry does not.

**Cargo.** Each dependency string is `name`, `name version`, or `name version (source)`. It must match one `[[package]]`. An ambiguous name produces a warning and no edge, rather than a guess.

**go.sum.** One component per module version. There is no import graph in the file.

**poetry.lock.** One component per `[[package]]`. Dependency tables are version constraints, so they are not emitted as edges. A second version of the same normalized name is kept and warned about. The same name and version, spelled with different PEP 503 separators, is one component.

**requirements.txt.** One component per pinned distribution. Extras (`requests[security]`) are ignored for identity, so they collapse into the same purl as the base pin. Environment markers are not evaluated; a pin with a marker is still recorded. A second pin of the same project at a different version is kept and warned about.

## Hashes

CycloneDX 1.6 `hashes[].content` is lowercase hex and must be 32, 40, 64, 96, or 128 characters. Base64 digests from npm, pnpm, and Go are decoded and re-encoded as hex. A hash that fails this mapping is omitted and a warning is recorded. The component is still emitted.

| Source | CycloneDX `alg` | `content` |
| --- | --- | --- |
| npm `integrity` and pnpm `resolution.integrity` `sha512-<base64>` | `SHA-512` | hex of the decoded digest |
| npm or pnpm `sha384-<base64>` | `SHA-384` | hex |
| npm or pnpm `sha256-<base64>` | `SHA-256` | hex |
| npm or pnpm `sha1-<base64>` | `SHA-1` | hex |
| Cargo `checksum`, or the v2 `[metadata]` key `checksum <name> <version> (<source>)` | `SHA-256` | the checksum, lowercased. This is the crates.io SHA-256 of the `.crate`. |
| go.sum `h1:<base64>` on the line **without** `/go.mod` | `SHA-256` | hex of the decoded digest. `h1` is Go's Hash1, a SHA-256 over the module. |
| requirements `--hash=sha256:<hex>` (also `sha384` and `sha512`) | `SHA-256` / `SHA-384` / `SHA-512` | the hex digest, lowercased |

Several npm integrity tokens (`sha512-... sha1-...`) become several hash objects, in the order they appear.

Not mapped (warning, hash omitted):

- npm and pnpm algorithms other than sha1, sha256, sha384, and sha512
- digests whose decoded length does not match the algorithm
- go.sum prefixes other than `h1`
- the `version/go.mod` line. That hash covers only the go.mod file. If it is the only line for a module version, the component is still emitted without `hashes`

Poetry `files[].hash` values are not component hashes. A package lists one digest per distribution file, and this tool does not pick one of them.

## Warnings

Warnings are not errors. The CLI prints each one to stderr as `warning: <message>` and still exits 0. Library callers read the same strings on `SbomResult.warnings`.

For requirements, the message includes the filename and line:

```text
warning: requirements.txt:8: unpinned requirement ignored: numpy>=1.26
warning: requirements.txt:10: editable requirement skipped (deferred): -e ./localpkg
```

Ignored with a warning, still a successful requirements SBOM:

- unpinned specifiers (`numpy>=1.26`, a bare name, `==1.*`)
- pip options such as `--index-url`, `-r`, and `-c`
- editable installs (`-e`, `--editable`) — deferred
- VCS URLs (`git+`, `hg+`, `svn+`, `bzr+`) — deferred
- direct references (`name @ URL`) and archive/URL lines — deferred
- unrecognized lines

Comments, blank lines, and `\` continuations are accepted. `--hash` may sit on the pin's logical line or on a following hash-only line.

## Deferred

These are documented so they are not mistaken for supported input. They do not block the ecosystems above.

- `uv.lock`
- Maven (`pom.xml`)
- Gradle (`build.gradle`, `build.gradle.kts`)
- editable, VCS, and direct-URL requirements
- hash algorithms this tool cannot place in a CycloneDX `hash-content` string (see the table above)

Passing a deferred lockfile name exits non-zero. Deferred requirement *lines* inside a requirements file are skipped with a warning.

## Tests

Fixtures under `tests/fixtures/` are small synthetic lockfiles written for this package.

```bash
.venv/bin/pytest
```

Tests do not use the network.

## License

MIT. See [LICENSE](LICENSE).
