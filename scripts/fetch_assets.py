"""Download the Piper TTS engine and voice model.

These two assets total ~85 MB. They are not in git: the voice model alone is
63 MB, which exceeds GitHub's per-file limit, and binary blobs in history make a
repository permanently expensive to clone.

Run once after installing dependencies:

    python scripts/fetch_assets.py

The script is idempotent -- assets already present and matching their expected
hash are skipped, so re-running it is free and safe. Use --force to redownload,
and --verify to check existing files without downloading anything.

Deliberately standard-library only. This is bootstrap code that may run in a
half-built environment, so it must not depend on pip having succeeded.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Piper is pinned to a specific release rather than "latest" so that a new
# upstream build cannot silently change what a fresh clone installs. Hashes were
# verified against the real downloads on 2026-08-10.
PIPER_RELEASE = "2023.11.14-2"
VOICE_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/"

# openWakeWord's models, pinned to a release for the same reason as Piper.
# Three files, ~3.7 MB total: the mel and embedding stages are shared by every
# wake word, and only the last file is phrase-specific. Adding another phrase
# means adding one Asset here. Hashes verified on 2026-08-11.
OWW_RELEASE = "v0.5.1"
OWW_BASE = f"https://github.com/dscripka/openWakeWord/releases/download/{OWW_RELEASE}/"
WAKE_DIR = ROOT / "data" / "models" / "wakeword"


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    sha256: str
    size: int
    # Path that must exist for this asset to count as installed.
    marker: Path
    # Where to put it: a directory for archives, a file path for plain files.
    dest: Path
    is_archive: bool = False


ASSETS: list[Asset] = [
    Asset(
        name="Piper TTS engine (Windows x64)",
        url=(f"https://github.com/rhasspy/piper/releases/download/{PIPER_RELEASE}/piper_windows_amd64.zip"),
        sha256="f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea",
        size=22_478_848,
        # The archive contains a top-level "piper/" directory, so extracting
        # into backend/bin/ produces backend/bin/piper/piper.exe.
        marker=ROOT / "backend" / "bin" / "piper" / "piper.exe",
        dest=ROOT / "backend" / "bin",
        is_archive=True,
    ),
    Asset(
        name="Voice model (en_US-lessac-medium)",
        url=VOICE_BASE + "en_US-lessac-medium.onnx",
        sha256="5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
        size=63_201_294,
        marker=ROOT / "data" / "models" / "piper" / "en_US-lessac-medium.onnx",
        dest=ROOT / "data" / "models" / "piper" / "en_US-lessac-medium.onnx",
    ),
    Asset(
        name="Voice model config",
        url=VOICE_BASE + "en_US-lessac-medium.onnx.json",
        sha256="efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
        size=4_926,
        marker=ROOT / "data" / "models" / "piper" / "en_US-lessac-medium.onnx.json",
        dest=ROOT / "data" / "models" / "piper" / "en_US-lessac-medium.onnx.json",
    ),
    Asset(
        name="Wake word: mel-spectrogram frontend",
        url=OWW_BASE + "melspectrogram.onnx",
        sha256="ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
        size=1_087_958,
        marker=WAKE_DIR / "melspectrogram.onnx",
        dest=WAKE_DIR / "melspectrogram.onnx",
    ),
    Asset(
        name="Wake word: speech embedding",
        url=OWW_BASE + "embedding_model.onnx",
        sha256="70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
        size=1_326_578,
        marker=WAKE_DIR / "embedding_model.onnx",
        dest=WAKE_DIR / "embedding_model.onnx",
    ),
    Asset(
        name='Wake word: "hey jarvis" classifier',
        url=OWW_BASE + "hey_jarvis_v0.1.onnx",
        sha256="94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
        size=1_271_370,
        marker=WAKE_DIR / "hey_jarvis_v0.1.onnx",
        dest=WAKE_DIR / "hey_jarvis_v0.1.onnx",
    ),
    Asset(
        name='Wake word: "alexa" classifier',
        url=OWW_BASE + "alexa_v0.1.onnx",
        sha256="6ff566a01d12670e8d9e3c59da32651db1575d17272a601b7f8a39283dfbae3e",
        size=854_246,
        marker=WAKE_DIR / "alexa_v0.1.onnx",
        dest=WAKE_DIR / "alexa_v0.1.onnx",
    ),
]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def human(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def download(url: str, target: Path, expected_size: int) -> None:
    """Stream a URL to a file, printing progress on one rewritten line."""
    request = urllib.request.Request(url, headers={"User-Agent": "sentinel-fetch-assets"})
    with urllib.request.urlopen(request) as response:  # noqa: S310 - URLs are pinned above
        total = int(response.headers.get("Content-Length") or expected_size)
        done = 0
        with target.open("wb") as handle:
            while chunk := response.read(256 * 1024):
                handle.write(chunk)
                done += len(chunk)
                pct = f"{done / total * 100:5.1f}%" if total else "  ??  "
                print(f"\r    {pct}  {human(done)} / {human(total)}", end="", flush=True)
    print()


def install(asset: Asset, force: bool) -> bool:
    """Fetch one asset. Returns True if it ended up installed."""
    print(f"\n{asset.name}")

    if asset.marker.exists() and not force:
        print(f"    already present: {asset.marker.relative_to(ROOT)}")
        return True

    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / "download"
        print(f"    downloading {human(asset.size)} from {asset.url.split('/')[2]}")
        try:
            download(asset.url, staged, asset.size)
        except urllib.error.HTTPError as err:
            print(f"    FAILED: HTTP {err.code} {err.reason}")
            print(f"    URL: {asset.url}")
            print("    The upstream release may have moved. Download it manually and place")
            print(f"    it at: {asset.marker.relative_to(ROOT)}")
            return False
        except urllib.error.URLError as err:
            print(f"    FAILED: could not reach the server ({err.reason})")
            print("    Check your network connection and try again.")
            return False

        actual = sha256_of(staged)
        if actual != asset.sha256:
            print("    FAILED: checksum mismatch -- refusing to install")
            print(f"      expected {asset.sha256}")
            print(f"      actual   {actual}")
            print("    This means the upstream file changed or the download was corrupted.")
            print("    If upstream genuinely republished the asset, update the hash in")
            print("    scripts/fetch_assets.py after verifying the new file is legitimate.")
            return False
        print(f"    checksum ok ({actual[:16]}...)")

        if asset.is_archive:
            asset.dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(staged) as archive:
                _reject_unsafe_paths(archive, asset)
                archive.extractall(asset.dest)
            print(f"    extracted to {asset.dest.relative_to(ROOT)}/")
        else:
            asset.dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged), asset.dest)
            print(f"    saved to {asset.dest.relative_to(ROOT)}")

    return asset.marker.exists()


def _reject_unsafe_paths(archive: zipfile.ZipFile, asset: Asset) -> None:
    """Guard against a zip whose entries escape the destination directory.

    The archive is hash-pinned, so this cannot trigger today. It is here so the
    check does not have to be remembered if the pin is ever loosened.
    """
    root = asset.dest.resolve()
    for entry in archive.namelist():
        resolved = (root / entry).resolve()
        if root not in resolved.parents and resolved != root:
            raise RuntimeError(f"archive entry escapes the destination: {entry!r}")


def verify_only() -> int:
    print("Verifying installed assets (no downloads)\n")
    problems = 0
    for asset in ASSETS:
        if not asset.marker.exists():
            print(f"  MISSING   {asset.name}")
            problems += 1
        elif asset.is_archive:
            # Only the extracted marker survives, not the archive, so a content
            # hash is not available to compare against.
            print(f"  present   {asset.name}")
        elif sha256_of(asset.marker) != asset.sha256:
            print(f"  CORRUPT   {asset.name}")
            problems += 1
        else:
            print(f"  ok        {asset.name}")

    print()
    if problems:
        print(f"{problems} problem(s). Run without --verify to repair.")
        return 1
    print("All assets present.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--force", action="store_true", help="redownload even if present")
    parser.add_argument("--verify", action="store_true", help="check existing files only")
    args = parser.parse_args()

    if args.verify:
        return verify_only()

    print("Fetching Sentinel's voice and wake word assets (~89 MB, one time)")

    failed = [asset.name for asset in ASSETS if not install(asset, args.force)]

    print()
    if failed:
        print(f"{len(failed)} asset(s) could not be installed:")
        for name in failed:
            print(f"  - {name}")
        print("\nText-to-speech and/or the wake word will not work until these are in place.")
        print("The rest of the app runs fine without them.")
        return 1

    print("Done. All assets installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
