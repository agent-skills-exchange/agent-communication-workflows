# SPDX-License-Identifier: GPL-3.0-only
"""Validate with pinned upstream code, not a copied marketplace implementation.

No network, installation, service access or runtime permission is involved.
Supply a separate checkout of briar-harness at the pin in validate.yml.
"""
import copy
import hashlib
from pathlib import Path
import sys

PIN = "39565f41e7743f64b3216106eabf9f7894aaf215"
HASHES = {
    "__init__.py": "3f7baaa20c09667820a315bde9230196920f35a31086b8abc5d09b8322f686de",
    "dependencies.py": "d9c9ab5d55f6279499389749701c0f0c25ced0ee20eecba5e4eb644fcc817b8d",
    "schemas/dependencies-v1.json": "4eb294994ba61661b5558ab5f60735bcb1404a137270bc4a6a806412a7a609ce",
}


def main():
    if len(sys.argv) != 2:
        raise SystemExit("supply the separate pinned marketplace checkout")
    source = Path(sys.argv[1]).resolve() / "src"
    package = source / "agent_skills_exchange"
    for relative, expected in HASHES.items():
        path = package / relative
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit("marketplace source identity mismatch")
    sys.path.insert(0, str(source))
    from agent_skills_exchange.dependencies import DependencyError, read_json, validate_manifest

    root = Path(__file__).resolve().parents[1]
    index = read_json(root / "dependencies.json")
    checked = 0
    for entry in index["skills"].values():
        path = (root / entry["manifest"]).resolve()
        if not path.is_relative_to(root):
            raise SystemExit("unconfined manifest")
        manifest = read_json(path)
        validate_manifest(manifest)
        # Regression cases must be rejected by the real upstream checker.
        invalid = copy.deepcopy(manifest)
        invalid["references"] = ["SKILL.md"]
        bad_feature = copy.deepcopy(manifest)
        bad_feature["platforms"][0]["applies_to"] = ["undeclared-feature"]
        bad_skill = copy.deepcopy(manifest)
        bad_skill["skills"] = [{"name": "unresolved", "source": "same-repository"}]
        for candidate in (invalid, bad_feature, bad_skill):
            try:
                validate_manifest(candidate)
            except DependencyError:
                continue
            raise SystemExit("marketplace rejection regression")
        checked += 1
    if not checked:
        raise SystemExit("no manifests validated")
    print(f"Validated {checked} manifests and {checked * 3} rejection cases against {PIN}")


if __name__ == "__main__":
    main()
