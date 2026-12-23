from __future__ import annotations

import hashlib
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
PACKAGE_NAME = "Local-AI-Studio"
ZIP_NAME = "Local-AI-Studio-v1.0.10-portable.zip"
FILES = ("LocalAIStudio.py", "Start-LocalAIStudio.vbs", "README.md", "LICENSE")
DATA_DIRS = ("assets", "outputs", "projects", "reports")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    missing = [name for name in FILES if not (ROOT / name).is_file()]
    if missing:
        raise SystemExit("Required release files are missing: " + ", ".join(missing))

    DIST.mkdir(parents=True, exist_ok=True)
    staging = DIST / PACKAGE_NAME
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()

    for name in FILES:
        shutil.copy2(ROOT / name, staging / name)

    data_root = staging / "Local-AI-Studio-Data"
    for name in DATA_DIRS:
        folder = data_root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".keep").write_text("", encoding="utf-8")

    archive = DIST / ZIP_NAME
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(DIST))

    with zipfile.ZipFile(archive, "r") as bundle:
        names = set(bundle.namelist())
        expected = {str(Path(PACKAGE_NAME) / name).replace("\\", "/") for name in FILES}
        expected.update(
            str(Path(PACKAGE_NAME) / "Local-AI-Studio-Data" / name / ".keep").replace("\\", "/")
            for name in DATA_DIRS
        )
        if names != expected:
            raise SystemExit(f"Unexpected Portable ZIP contents. Expected {sorted(expected)}, got {sorted(names)}")
        forbidden = ("config.json", ".json", ".log", "projects/", "outputs/", "reports/", "assets/")
        # Only the four empty data-directory marker files are allowed below the data root.
        for name in names:
            if name.endswith((".json", ".log")):
                raise SystemExit("Runtime data leaked into Portable ZIP: " + name)
            if "Local-AI-Studio-Data/" in name and not name.endswith("/.keep"):
                raise SystemExit("Unexpected runtime data in Portable ZIP: " + name)

    checksum = sha256(archive)
    checksum_path = archive.with_suffix(archive.suffix + ".sha256")
    checksum_path.write_text(f"{checksum}  {archive.name}\\n", encoding="ascii")
    print(f"Portable ZIP: {archive}")
    print(f"Size: {archive.stat().st_size} bytes")
    print(f"SHA-256: {checksum}")


if __name__ == "__main__":
    main()
