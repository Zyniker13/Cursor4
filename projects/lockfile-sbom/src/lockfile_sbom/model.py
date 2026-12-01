"""In-memory SBOM pieces shared by the parsers and the CycloneDX emitter."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class HashDigest:
    """One CycloneDX hash. ``content`` is lowercase hexadecimal."""

    alg: str
    content: str


@dataclass
class Component:
    """A CycloneDX component. ``bom_ref`` is unique inside one document."""

    name: str
    bom_ref: str
    type: str = "library"
    version: str | None = None
    purl: str | None = None
    hashes: list[HashDigest] = field(default_factory=list)


@dataclass
class Inventory:
    """Parsed lockfile before serial numbers and JSON formatting are applied.

    ``edges`` is ``None`` when the format does not record dependency edges.
    A dict (even an empty one) means the document should include ``dependencies``.
    """

    root: Component
    components: list[Component]
    edges: dict[str, set[str]] | None
    warnings: list[str]


@dataclass(frozen=True)
class SbomResult:
    """Public result of :func:`lockfile_sbom.generate`."""

    document: dict
    warnings: list[str]


def generic_application() -> Component:
    """Root used when the lockfile does not name a single root package."""

    return Component(type="application", name="application", bom_ref="application")


def merge_hashes(dest: Component, src: Component, warnings: list[str]) -> None:
    """Copy hashes from ``src`` onto ``dest``. Conflicting digests keep the first."""

    have = {digest.alg: digest.content for digest in dest.hashes}
    for digest in src.hashes:
        current = have.get(digest.alg)
        if current is None:
            dest.hashes.append(digest)
            have[digest.alg] = digest.content
        elif current != digest.content:
            warnings.append(
                f"{dest.bom_ref}: conflicting {digest.alg} hash; keeping the first"
            )


def dedupe_components(components: list[Component], warnings: list[str]) -> list[Component]:
    """Collapse components that share a bom-ref and sort the result by that ref."""

    by_ref: dict[str, Component] = {}
    for component in components:
        existing = by_ref.get(component.bom_ref)
        if existing is None:
            by_ref[component.bom_ref] = component
            continue
        if existing.name != component.name or existing.version != component.version:
            warnings.append(
                f"{component.bom_ref}: duplicate bom-ref with a different name or "
                "version; keeping the first"
            )
        merge_hashes(existing, component, warnings)
    return [by_ref[ref] for ref in sorted(by_ref)]


def finalize(
    root: Component, components: list[Component], warnings: list[str]
) -> list[Component]:
    """Dedupe libraries and fold any component that repeats the root ref into the root."""

    kept: list[Component] = []
    for component in dedupe_components(components, warnings):
        if component.bom_ref == root.bom_ref:
            merge_hashes(root, component, warnings)
            continue
        kept.append(component)
    return kept
