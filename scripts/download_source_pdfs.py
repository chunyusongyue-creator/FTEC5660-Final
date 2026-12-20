"""Download and verify the official source filings listed in DATA_MANIFEST.md.

The PDFs are intentionally ignored by Git. This script fetches all 11 source
filings from their official CNINFO (巨潮资讯) direct links into the paths used by
the project, then verifies each file's byte size and SHA-256.

Existing files that match the manifest are skipped. A mismatched file is never
overwritten: the script reports the mismatch and stops without fetching it.
If an official link is unavailable, use the manual fallback in DATA_MANIFEST.md;
do not bypass access restrictions.

Usage:
    python scripts/download_source_pdfs.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHUNK_SIZE = 1024 * 1024
TIMEOUT_SECONDS = 60
USER_AGENT = "AlphaResearch-FTEC5660/1.0 (official-source PDF downloader)"


@dataclass(frozen=True)
class SourcePDF:
    relative_path: str
    url: str
    size: int
    sha256: str


SOURCE_PDFS: tuple[SourcePDF, ...] = (
    SourcePDF(
        "data/raw/000333_2023_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2024-03-28/1219429374.PDF",
        6617110,
        "22f4915d91ada74a37eab8d074aef4c15420f3b1a8b5f5bd5777c00f97d58b86",
    ),
    SourcePDF(
        "data/raw/000333_2024_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2025-03-29/1222951181.PDF",
        6737887,
        "b17a9b9b84bca1d2a4e4a3cadc5dd5ba5c85e3f1fd2d758acd3315b5b040ecd9",
    ),
    SourcePDF(
        "data/raw/000333_2025_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2026-03-31/1225065145.PDF",
        5942399,
        "16f95f70527db59dcf2736f276a9479cf7ee917e5f71e4f6cbbe83acbad9f4b6",
    ),
    SourcePDF(
        "data/raw/000651_2023_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2024-04-30/1219928418.PDF",
        3911496,
        "32ebc475a2291ce4f1b5c1a9f9da55227e03192f07e75041e976c29d213ec8aa",
    ),
    SourcePDF(
        "data/raw/000651_2024_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2025-04-28/1223330631.PDF",
        5087621,
        "c7184706caf5f57c04a795990967cfc4f4253024e02f8bdaffe2b260df2c6006",
    ),
    SourcePDF(
        "data/raw/000651_2025_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2026-04-29/1225250396.PDF",
        2350012,
        "7cc972f2d199e2ec3797cc5da479e8268afa59b77875770de3bcd3648242fb8c",
    ),
    SourcePDF(
        "data/raw/002594_2023_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2024-03-27/1219412018.PDF",
        9638124,
        "959b00a12055470a63962303d90557dca90e84d104d92025aeb70805aa7cc036",
    ),
    SourcePDF(
        "data/raw/002594_2024_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2025-03-25/1222881496.PDF",
        10092140,
        "e9c2d7fdd088e151ccb6c8ad3d95587b2b014b10f2c9731508d23ce07fde4de3",
    ),
    SourcePDF(
        "data/raw/002594_2025_annual.pdf",
        "https://static.cninfo.com.cn/finalpage/2026-03-28/1225045351.PDF",
        7533972,
        "710d8b2e08e37ba521f1c4071d2c3e2369d3cadabc21a45073215d9f72138b0b",
    ),
    SourcePDF(
        "data/uploads/final/midea_2025_q3.pdf",
        "https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF",
        526944,
        "9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90",
    ),
    SourcePDF(
        "data/uploads/final/midea_2026_q3.pdf",
        "https://static.cninfo.com.cn/finalpage/2026-10-30/1225645132.PDF",
        541279,
        "9c52a6175a6f41e4dec481127e278dfe3dc832901defd0e4ed053a47cc597805",
    ),
)


class DownloadError(RuntimeError):
    """Raised when a file cannot be verified or safely written."""


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a local file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def matches_manifest(path: Path, source: SourcePDF) -> bool:
    """Check both the byte size and the SHA-256 recorded in the manifest."""
    return (
        path.is_file()
        and path.stat().st_size == source.size
        and sha256_file(path) == source.sha256
    )


def _describe_mismatch(path: Path, source: SourcePDF) -> str:
    actual_size = path.stat().st_size
    actual_sha256 = sha256_file(path) if path.is_file() else "not a regular file"
    return (
        f"expected {source.size} bytes with SHA-256 {source.sha256}, "
        f"found {actual_size} bytes with SHA-256 {actual_sha256}"
    )


def _download(source: SourcePDF, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".part", dir=target.parent
    )
    temporary = Path(temporary_name)
    request = urllib.request.Request(
        source.url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,*/*;q=0.8"},
    )
    try:
        with os.fdopen(fd, "wb") as output:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                status = getattr(response, "status", None)
                if status is not None and status != 200:
                    raise DownloadError(f"official server returned HTTP {status}")
                for chunk in iter(lambda: response.read(CHUNK_SIZE), b""):
                    output.write(chunk)

        if (
            temporary.stat().st_size != source.size
            or sha256_file(temporary) != source.sha256
        ):
            raise DownloadError(
                "downloaded file does not match the manifest: "
                + _describe_mismatch(temporary, source)
            )
        if target.exists():
            if matches_manifest(target, source):
                return
            raise DownloadError(
                f"{source.relative_path} appeared during download and does not "
                "match the manifest; the existing file was not overwritten"
            )
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def download_one(source: SourcePDF, root: Path = ROOT) -> str:
    """Return ``skipped`` or ``downloaded`` for one manifest entry."""
    target = root / source.relative_path
    if target.exists():
        if matches_manifest(target, source):
            return "skipped"
        raise DownloadError(
            f"{source.relative_path} does not match the manifest "
            f"({_describe_mismatch(target, source)}); the existing file was not "
            "overwritten. Move or rename it manually, then rerun."
        )

    _download(source, target)
    return "downloaded"


def main() -> int:
    failures = 0
    counts = {"skipped": 0, "downloaded": 0}
    for source in SOURCE_PDFS:
        try:
            outcome = download_one(source)
        except (DownloadError, urllib.error.URLError, OSError) as exc:
            failures += 1
            print(f"ERROR {source.relative_path}: {exc}", file=sys.stderr)
            continue
        counts[outcome] += 1
        label = "SKIP" if outcome == "skipped" else "GET "
        print(f"{label} {source.relative_path}")

    print(
        f"Summary: {counts['downloaded']} downloaded, {counts['skipped']} skipped, "
        f"{failures} failed (expected {len(SOURCE_PDFS)} files)."
    )
    if failures:
        print(
            "Some files failed. Use the official links and manual fallback in "
            "DATA_MANIFEST.md; do not bypass access restrictions. Existing "
            "mismatched files were left untouched.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
