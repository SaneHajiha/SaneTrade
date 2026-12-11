"""Defensive source checks and CycloneDX inventory for the locked stack."""

import argparse
import ast
import json
import re
import subprocess
import tomllib
from fnmatch import fnmatchcase
from importlib.metadata import distributions
from urllib.parse import quote

from tools.spec import ROOT

ASSIGNMENT = re.compile(
    r"""(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b["']?\s*[:=]\s*["']([^"'\s]+)"""
)
KEY = re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
TOKEN = re.compile(r"(?<!\w)(?:gh[pousr]_[A-Za-z0-9]{30,}|AKIA[A-Z0-9]{16})(?!\w)")
PLACEHOLDERS = {"placeholder", "changeme", "example", "replace-me", "redacted"}
TRADE = re.compile(
    r"\b(?:order_send|order_check|OrderSend(?:Async)?|CTrade|PositionOpen|trade_request)\b",
    re.IGNORECASE,
)
PERMISSIVE = {
    "MIT",
    "BSD",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "0BSD",
    "Apache-2.0",
    "Apache 2.0",
    "ISC",
    "PSF",
    "PSFL",
    "PSF-2.0",
    "Python-2.0",
    "Python-2.0.1",
    "NCSA",
    "Zlib",
    "PostgreSQL",
}


def scan_text(content):
    result = []
    for number, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            # Token and private key checks still apply to comments.
            line = re.sub(r"^\s*#+\s*", "", line)
        matches = ASSIGNMENT.findall(line)
        if (
            KEY.search(line)
            or TOKEN.search(line)
            or any(
                len(value) >= 12
                and value.lower() not in PLACEHOLDERS
                and not value.startswith(("$", "{", "<"))
                for value in matches
            )
        ):
            result.append(number)
    return result


def secret_hits(staged=False):
    args = (
        ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]
        if staged
        else ["ls-files", "-z"]
    )
    names = subprocess.check_output(["git", *args], cwd=ROOT).decode().split("\0")
    result = []
    for name in filter(None, names):
        path = ROOT / name
        if not path.is_file() and not staged:
            continue
        data = (
            subprocess.check_output(["git", "show", f":{name}"], cwd=ROOT)
            if staged
            else path.read_bytes()
        )
        if b"\x00" not in data:
            result.extend(f"{name}:{number}" for number in scan_text(data.decode(errors="replace")))
    return result


def trade_hits():
    results = []
    bridge = ROOT / "services/mt5-bridge-ro"
    exporter = ROOT / "mt5/exporter"
    for path in bridge.rglob("*.py"):
        if any(part in {".venv", "build"} for part in path.relative_to(bridge).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.alias):
                value = node.name
            elif isinstance(node, ast.Attribute):
                value = node.attr
            elif isinstance(node, ast.Name):
                value = node.id
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
            else:
                continue
            if TRADE.search(value):
                results.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    for path in exporter.rglob("*"):
        if path.suffix.casefold() in {".mq5", ".mqh"}:
            for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
                if TRADE.search(line):
                    results.append(f"{path.relative_to(ROOT)}:{n}")
    for path in (ROOT / "mt5").rglob("*"):
        if path.suffix.casefold() in {".mq5", ".mqh"} and not any(
            path.is_relative_to(ROOT / section) for section in ("mt5/exporter", "mt5/oracle_ea")
        ):
            results.append(str(path.relative_to(ROOT)))
    return sorted(set(results))


def license_allowed(name, license_id, exceptions):
    license_id = license_id.strip()
    # Restrict the classifier to known expressions or exact ADR allowlist records.
    atoms = set(re.split(r" (?:AND|OR) ", license_id.strip("()")))
    if " AND " in license_id and atoms <= PERMISSIVE:
        return True
    if (
        " OR " in license_id
        and atoms & PERMISSIVE
        and not any(item.startswith(("GPL", "AGPL", "SSPL", "BUSL")) for item in atoms - PERMISSIVE)
    ):
        return True
    if license_id in PERMISSIVE:
        return True
    for pattern, entry in exceptions.items():
        if (
            fnmatchcase(name, pattern)
            and license_id == entry["license"]
            and entry["scope"]
            and list((ROOT / "docs/adr").glob(entry["adr"] + ".md"))
        ):
            return True
    return False


def python_license(metadata):
    if expression := metadata.get("License-Expression"):
        return expression
    license_id = (metadata.get("License") or "").strip()
    if license_id in PERMISSIVE:
        return license_id
    aliases = {
        "Apache Software License": "Apache-2.0",
        "BSD License": "BSD",
        "MIT License": "MIT",
        "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
        "Python Software Foundation License": "PSF-2.0",
    }
    for classifier in metadata.get_all("Classifier", []):
        if classifier.startswith("License :: OSI Approved :: "):
            if alias := aliases.get(classifier.split(" :: ")[-1]):
                return alias
    return license_id or "NOASSERTION"


def inventory():
    def canonical(name):
        return re.sub(r"[-_.]+", "-", name.lower())

    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {
        (item["name"], item["version"]): item
        for item in lock["package"]
        if "registry" in item["source"]
    }
    installed = {(canonical(d.name), d.version): d.metadata for d in distributions()}
    components = []
    for (name, version), item in locked.items():
        artifacts = item.get("wheels", []) + ([item["sdist"]] if "sdist" in item else [])
        hashes = sorted({entry["hash"] for entry in artifacts})
        if not hashes or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", digest) for digest in hashes):
            raise ValueError(f"No valid locked artifacts for {name}")
        # Non-installed Python entries can be selected on another target platform.
        metadata = installed.get((name, version))
        if metadata is None:
            peer_licenses = json.loads(
                (ROOT / "infra/python-platform-licenses.json").read_text(encoding="utf-8")
            )
            license_id = peer_licenses.get(f"{name}=={version}", "NOASSERTION")
        else:
            license_id = python_license(metadata)
        components.append(("python", name, version, license_id, hashes, "pypi"))
    npm = json.loads((ROOT / "apps/web/package-lock.json").read_text(encoding="utf-8"))
    for path, item in npm["packages"].items():
        if not path:
            continue
        name = path.split("node_modules/")[-1]
        integrity = item.get("integrity", "")
        if not re.fullmatch(r"sha(?:256|384|512)-[A-Za-z0-9+/=]+", integrity):
            raise ValueError(f"No locked integrity hash for {name}")
        components.append(
            ("npm", name, item["version"], item.get("license", "NOASSERTION"), [integrity], "npm")
        )
    return components


def sbom(destination):
    exceptions = json.loads((ROOT / "infra/licenses.json").read_text(encoding="utf-8"))
    entries, failures = {}, []
    for scope, name, version, license_id, hashes, ecosystem in inventory():
        purl = f"pkg:{ecosystem}/{quote(name, safe='/')}@{version}"
        entries[purl] = {
            "bom-ref": purl,
            "purl": purl,
            "type": "library",
            "name": name,
            "version": version,
            "licenses": [{"license": {"name": license_id}}],
            "properties": [
                {"name": "sanetrade:lock-integrity", "value": hash_} for hash_ in hashes
            ],
        }
        if not license_allowed(name, license_id, exceptions[scope]):
            failures.append(f"{name} {version}: {license_id[:100]}")
    report = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "components": [entries[key] for key in sorted(entries)],
    }
    destination.parent.mkdir(exist_ok=True, parents=True)
    destination.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"CycloneDX components: {len(entries)}")
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["secrets", "trade", "sbom"])
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--output", default="evidence/G0-E/sbom.cdx.json")
    args = parser.parse_args()
    if args.command == "sbom":
        hits = sbom(ROOT / args.output)
    elif args.command == "trade":
        hits = trade_hits()
    else:
        hits = secret_hits(args.staged)
    print("\n".join(hits) if hits else f"{args.command}: checks passed")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
