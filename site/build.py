"""Build the Keep website with the unchanged, vendored Smart Tools theme."""

import importlib
from pathlib import Path
import runpy
import shutil
import sys
import xml.etree.ElementTree as ET


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    theme = root / "site/theme"
    sys.path.insert(0, str(theme))
    namespace = runpy.run_path(str(theme / "build.py"))
    namespace["PAGES"]["keep"] = {
        "name": "Keep",
        "repository": "amplifier-smart-tool-keep",
        "owner": "robotdad",
    }
    artwork = ET.parse(root / "site/assets/logo.svg").getroot()
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    # Register the product mark without forking shared renderer or theme files.
    graphics = importlib.import_module("graphics")
    graphics.ARTWORK["keep"] = "".join(ET.tostring(child, encoding="unicode") for child in artwork)
    namespace["main"]()
    output = Path(sys.argv[sys.argv.index("--output") + 1]).resolve() if "--output" in sys.argv else root / "_site"
    page = output / "index.html"
    page.write_text(
        page.read_text(encoding="utf-8").replace(
            "</head>", '<link rel="stylesheet" href="./assets/product.css"></head>'
        ),
        encoding="utf-8",
    )
    identity_dir = root / "site/identity"
    if identity_dir.is_dir():
        shutil.copytree(identity_dir, output / "identity", dirs_exist_ok=True)


if __name__ == "__main__":
    main()
