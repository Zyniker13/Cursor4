import json
import subprocess
import sys


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "jsonschema2020", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_valid_invalid_and_json(tmp_path):
    schema = tmp_path / "schema.json"
    instance = tmp_path / "instance.json"
    schema.write_text(json.dumps({"type": "integer", "minimum": 0}), encoding="utf-8")
    instance.write_text("1", encoding="utf-8")
    good = _run(str(schema), str(instance))
    assert good.returncode == 0
    assert good.stdout == ""
    assert good.stderr == ""

    instance.write_text("-3", encoding="utf-8")
    bad = _run(str(schema), str(instance))
    assert bad.returncode == 1
    assert "minimum" in bad.stderr
    assert bad.stdout == ""

    listed = _run("--json", str(schema), str(instance))
    assert listed.returncode == 1
    payload = json.loads(listed.stdout)
    assert payload["ok"] is False
    assert payload["errors"]
    assert {"keyword", "instance_path", "schema_path", "message"} <= payload["errors"][0].keys()
    assert "minimum" in listed.stderr

    instance.write_text("2", encoding="utf-8")
    listed_ok = _run("--json", str(schema), str(instance))
    assert listed_ok.returncode == 0
    assert json.loads(listed_ok.stdout) == {"ok": True, "errors": []}


def test_cli_formats_and_registry(tmp_path):
    schema = tmp_path / "schema.json"
    instance = tmp_path / "instance.json"
    schema.write_text(json.dumps({"format": "email"}), encoding="utf-8")
    instance.write_text(json.dumps("nope"), encoding="utf-8")
    assert _run(str(schema), str(instance)).returncode == 0
    asserted = _run("--formats", str(schema), str(instance))
    assert asserted.returncode == 1
    assert "format" in asserted.stderr

    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({"https://example.com/n.json": {"type": "string"}}),
        encoding="utf-8",
    )
    schema.write_text(json.dumps({"$ref": "https://example.com/n.json"}), encoding="utf-8")
    instance.write_text(json.dumps("ok"), encoding="utf-8")
    assert _run("--registry", str(registry), str(schema), str(instance)).returncode == 0
    instance.write_text("1", encoding="utf-8")
    assert _run("--registry", str(registry), str(schema), str(instance)).returncode == 1


def test_cli_usage_errors(tmp_path):
    missing = _run(str(tmp_path / "nope.json"), str(tmp_path / "also.json"))
    assert missing.returncode == 2
    assert "error:" in missing.stderr

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    instance = tmp_path / "instance.json"
    instance.write_text("1", encoding="utf-8")
    invalid = _run(str(broken), str(instance))
    assert invalid.returncode == 2
    assert "invalid JSON" in invalid.stderr

    usage = _run()
    assert usage.returncode == 2
