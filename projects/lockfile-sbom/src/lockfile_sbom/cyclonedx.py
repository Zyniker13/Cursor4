"""Emit a CycloneDX 1.6 JSON document from a parsed inventory."""

from __future__ import annotations

import json
import re
import uuid

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.model import Component, Inventory

# CycloneDX 1.6 serialNumber pattern. The UUID must be lowercase.
_SERIAL = re.compile(
    r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def new_serial_number() -> str:
    return f"urn:uuid:{uuid.uuid4()}"


def component_object(component: Component) -> dict:
    """Serialize one component. Empty optional fields are left out."""

    document: dict = {
        "type": component.type,
        "bom-ref": component.bom_ref,
        "name": component.name,
    }
    if component.version is not None:
        document["version"] = component.version
    if component.purl is not None:
        document["purl"] = component.purl
    if component.hashes:
        document["hashes"] = [
            {"alg": digest.alg, "content": digest.content} for digest in component.hashes
        ]
    return document


def to_cyclonedx(inventory: Inventory, *, serial_number: str | None = None) -> dict:
    """Build the JSON-ready document. Dependency edges are omitted when unknown."""

    serial = new_serial_number() if serial_number is None else serial_number
    if _SERIAL.match(serial) is None:
        raise LockfileError(
            "serialNumber must be urn:uuid: followed by a lowercase RFC 4122 UUID"
        )

    refs = [inventory.root.bom_ref, *[component.bom_ref for component in inventory.components]]
    if len(refs) != len(set(refs)):
        raise LockfileError("internal error: duplicate bom-ref in the SBOM")

    document: dict = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": serial,
        "version": 1,
        "metadata": {"component": component_object(inventory.root)},
        "components": [component_object(component) for component in inventory.components],
    }
    if inventory.edges is not None:
        edges = inventory.edges
        document["dependencies"] = [
            {"ref": ref, "dependsOn": sorted(edges.get(ref, ()))} for ref in sorted(refs)
        ]
    return document


def dump_json(document: dict) -> str:
    """Pretty-print a document the way the CLI writes it."""

    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
