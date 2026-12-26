"""Rebuild remotecode_mcp.vsix from vscode/ without Node: a .vsix is a zip with a manifest."""
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VSIX = ROOT / "remotecode_mcp.vsix"
SOURCES = {"extension/extension.js": "extension.js", "extension/package.json": "package.json",
           "extension/readme.md": "README.md", "extension/LICENSE.txt": "LICENSE"}


def main() -> None:
    version = json.loads((ROOT / "vscode/package.json").read_text(encoding="utf-8"))["version"]
    with zipfile.ZipFile(VSIX) as old:
        manifest = old.read("extension.vsixmanifest").decode("utf-8")
        types = old.read("[Content_Types].xml")
    manifest, count = re.subn(r'(<Identity [^>]*Version=")[^"]+', rf"\g<1>{version}", manifest)
    if count != 1:
        raise SystemExit("Could not set the version in the manifest")
    with zipfile.ZipFile(VSIX, "w", zipfile.ZIP_DEFLATED) as new:
        new.writestr("extension.vsixmanifest", manifest)
        new.writestr("[Content_Types].xml", types)
        for name, source in SOURCES.items():
            new.write(ROOT / "vscode" / source, name)
    print(f"Built {VSIX.name} {version}")


if __name__ == "__main__":
    main()
