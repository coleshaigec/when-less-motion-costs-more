"""Regenerate the selected paper figures from bundled campaign-derived evidence."""

import hashlib
import json
import os
import re
import sys
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE if (HERE / "figure_manifest.json").is_file() else HERE / "outputs/p4-submission-staging"
MANIFEST = ROOT / "figure_manifest.json"


def check_pdf(path):
    pdf = path.read_bytes()
    if not (
        pdf.startswith(b"%PDF-")
        and pdf.rstrip().endswith(b"%%EOF")
        and re.search(rb"/Type\s*/Page\b", pdf)
        and re.search(rb"/MediaBox\s*\[", pdf)
    ):
        raise ValueError(f"Invalid page structure in {path.name}")
    if re.search(rb"/Subtype\s*/Image\b", pdf):
        raise ValueError(f"Unexpected raster image in the vector PDF {path.name}")


def check_png(path):
    from PIL import Image

    with Image.open(path) as image:
        image.load()
        if image.format != "PNG" or any(abs(v - 300) > 0.05 for v in image.info["dpi"]):
            raise ValueError(f"Expected a readable 300 DPI PNG at {path.name}")


def main():
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled for the evidence checks")
    sys.dont_write_bytecode = True
    os.environ.setdefault("MPLBACKEND", "Agg")
    if not MANIFEST.is_file():
        raise FileNotFoundError(f"Missing figure inventory at {MANIFEST}")
    sys.path.insert(0, str(ROOT))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    entries = [item for item in manifest["figures"] if item["enabled"]]
    if not entries:
        raise ValueError("Enable at least one exhibit in figure_manifest.json")
    destinations = []
    for item in entries:
        for field, suffix in (("output_filename", ".pdf"), ("preview_filename", ".png")):
            rel = Path(item[field])
            if rel.parent != Path("figures") or rel.suffix != suffix:
                raise ValueError(f"Expected figures/<name>{suffix}, got {rel}")
            destinations.append(rel)
    if len(set(destinations)) != len(destinations):
        raise ValueError("Duplicate selected figure filenames")
    checksums = json.loads((ROOT / "provenance" / "input-sha256.json").read_text(encoding="utf-8"))
    for name, expected in checksums.items():
        with (ROOT / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Archived input checksum differs for {name}")

    from plotting import common

    final = ROOT / "figures"
    final.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix=".figure-build-", dir=ROOT) as working:
        common.FIGURES = Path(working)
        common.SELECTION = {item["figure_id"] for item in entries}
        calls = dict.fromkeys(item["generating_function"] for item in entries)
        for call in calls:
            module, function = call.split(":")
            getattr(import_module(module), function)()
        for item in entries:
            name = item["figure_id"]
            check_pdf(common.FIGURES / f"{name}.pdf")
            check_png(common.FIGURES / f"{name}.png")
        for item in entries:
            stem = item["figure_id"]
            for field, suffix in (("output_filename", ".pdf"), ("preview_filename", ".png")):
                (common.FIGURES / f"{stem}{suffix}").replace(ROOT / item[field])
    print(
        f"Regenerated and verified {len(entries)} vector PDFs and {len(entries)} "
        f"300 DPI PNGs in {final}"
    )


if __name__ == "__main__":
    main()
