"""Download public, de-identified DICOM series into ``data/<dataset_name>/``.

Curated, no-login sources covering the organs the demo needs — spleen, brain,
breast, heart — plus a few extra regions ("other"):

* ``saga-it.com/dicom/samples``  — de-identified single-series .zip mirrors of
  public TCIA studies (CT/MR/MG/NM), each zip holds one flat series folder.
* Zenodo records                 — licensed open datasets (heart CT, cardiac MR,
  CHAOS abdomen CT + MR including the spleen).

Large archives (CHAOS, ~890 MB) are never downloaded whole: their zip central
directory is read over HTTP range requests and only the selected case is
fetched. Every extracted instance is then re-read with pydicom and the result
is written to ``data/DATASETS.md``.

Usage:
    python scripts/download_public_dicom.py                 # download everything
    python scripts/download_public_dicom.py --list           # show the manifest
    python scripts/download_public_dicom.py --only brain_MR_upenn_gbm
    python scripts/download_public_dicom.py --out data --jobs 4
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import urllib.error
import urllib.request
import zipfile
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

# Make the project root importable when run from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

USER_AGENT = "Anato3D-sample-downloader/1.0 (research/education; public DICOM fetch)"
SAGA_BASE = "https://saga-it.com/dicom/samples/files/{slug}/series.zip"
ZENODO_FILE = "https://zenodo.org/api/records/{record}/files/{name}/content"

# per-chunk progress is transient; with parallel downloads it only garbles stdout
_VERBOSE = False


@dataclass
class Dataset:
    name: str                 # folder name under data/
    organ: str                # anatomy label used in the inventory
    modality: str             # CT / MR / MG / NM / ...
    kind: str                 # "zip" | "zenodo_zip" | "remote_prefix"
    url: str
    source: str               # human readable provenance page
    license: str = ""
    note: str = ""
    prefix: str = ""          # for kind=remote_prefix: entry prefix inside the archive
    fields: dict = field(default_factory=dict)  # extra (zenodo record/name)


SAGA = "Saga IT — sample DICOM catalog (de-identified TCIA mirrors)"
CHAOS_ZIP = ZENODO_FILE.format(record=3431873, name="CHAOS_Train_Sets.zip")

DATASETS: list[Dataset] = [
    # --- brain ------------------------------------------------------------
    Dataset("brain_MR_upenn_gbm", "brain", "MR", "zip",
            SAGA_BASE.format(slug="mr-brain-upenn-gbm"), SAGA, "CC BY 4.0 (TCIA)",
            "UPENN-GBM brain MR, axial T2 series"),
    Dataset("brain_MR_head_vestibular_schwannoma", "brain / head", "MR", "zip",
            SAGA_BASE.format(slug="mr-head-vestibular-schwannoma"), SAGA, "CC BY 4.0 (TCIA)",
            "Brain MR (vestibular schwannoma protocol)"),
    # --- breast -----------------------------------------------------------
    Dataset("breast_MR_ispy1", "breast", "MR", "zip",
            SAGA_BASE.format(slug="mr-breast-ispy1"), SAGA, "CC BY 4.0 (TCIA)",
            "I-SPY1 breast dynamic MR"),
    Dataset("breast_MG_cbis_ddsm", "breast", "MG", "zip",
            SAGA_BASE.format(slug="mg-mammography-cbis-ddsm"), SAGA, "CC BY 4.0 (TCIA)",
            "CBIS-DDSM mammography"),
    Dataset("breast_MG_cmmd", "breast", "MG", "zip",
            SAGA_BASE.format(slug="mg-mammography-cmmd"), SAGA, "CC BY 4.0 (TCIA)",
            "CMMD mammography"),
    # --- heart ------------------------------------------------------------
    Dataset("heart_CT_pcir_torso", "heart / torso", "CT", "zenodo_zip",
            ZENODO_FILE.format(record=18225140, name="PCIR_98890234_20010101_7.zip"),
            "Zenodo 10.5281/zenodo.18225140 (from Kaggle heart-ct)", "CC0",
            "Cardiac/Thoracic CT, 107 axial instances"),
    Dataset("heart_MR_sunnybrook_sc_n_09", "heart", "MR", "remote_prefix",
            "https://downloads.sourceforge.net/project/cardiac-mr/"
            "Sunnybrook%20Cardiac%20MR%20Database%20DICOMPart1.zip",
            "SourceForge cardiac-mr — Sunnybrook Cardiac MR Database (2009 LV segmentation challenge)",
            "CC0",
            "Cine SSFP cardiac MR, short-axis stack, case SC-N-09",
            prefix="Sunnybrook Cardiac MR Database DICOMPart1/OnlineDataDICOM/SC-N-09/"),
    Dataset("heart_NM_cardiac_varepop", "heart", "NM", "zip",
            SAGA_BASE.format(slug="nm-cardiac-varepop-apollo"), SAGA, "CC BY 4.0 (TCIA)",
            "Extra modality: cardiac nuclear-medicine study"),
    # --- spleen -----------------------------------------------------------
    Dataset("spleen_CT_chaos_case2", "spleen / abdomen", "CT", "remote_prefix",
            CHAOS_ZIP, "Zenodo 10.5281/zenodo.3431873 (CHAOS challenge)",
            "CC BY-NC-SA 4.0",
            "CHAOS abdominal CT case 2 — spleen, liver, kidneys (+ spleen ground truth)",
            prefix="Train_Sets/CT/2/"),
    Dataset("spleen_MR_chaos_case1", "spleen / abdomen", "MR", "remote_prefix",
            CHAOS_ZIP, "Zenodo 10.5281/zenodo.3431873 (CHAOS challenge)",
            "CC BY-NC-SA 4.0",
            "CHAOS abdominal MR case 1 (T1DUAL + T2SPIR) — spleen in FOV",
            prefix="Train_Sets/MR/1/"),
    # --- other regions ----------------------------------------------------
    Dataset("abdomen_CT_kits_kidney", "abdomen / kidney", "CT", "zip",
            SAGA_BASE.format(slug="ct-abdomen-c4kc-kits"), SAGA, "CC BY 4.0 (TCIA)",
            "KiTS abdominal CT (kidney tumours), upper abdomen incl. spleen"),
    Dataset("abdomen_CT_pancreas_ct", "abdomen / pancreas", "CT", "zip",
            SAGA_BASE.format(slug="ct-pancreas-pancreas-ct"), SAGA, "CC BY 4.0 (TCIA)",
            "Pancreas-CT abdominal volume"),
    Dataset("chest_CT_lidc_idri", "chest / lungs", "CT", "zip",
            SAGA_BASE.format(slug="ct-chest-lidc-idri"), SAGA, "CC BY 4.0 (TCIA)",
            "LIDC-IDRI chest CT"),
    Dataset("prostate_MR_prostatex", "pelvis / prostate", "MR", "zip",
            SAGA_BASE.format(slug="mr-prostate-prostatex"), SAGA, "CC BY 4.0 (TCIA)",
            "SPIE-AAPM PROSTATEx prostate MR"),
]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _open(url: str, byte_range: tuple[int, int] | None = None, timeout: int = 120):
    headers = {"User-Agent": USER_AGENT}
    if byte_range is not None:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (https sources only)


def download(url: str, dest: Path, label: str = "") -> None:
    """Stream ``url`` to ``dest`` with retries and a one-line progress report."""
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            with _open(url, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                with open(dest, "wb") as fh:
                    while True:
                        chunk = resp.read(1 << 16)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        if _VERBOSE and total and (done >> 22) != ((done - len(chunk)) >> 22):
                            print(f"\n    {label or dest.name}: {done/1e6:6.1f}/"
                                  f"{total/1e6:.1f} MB", end="", flush=True)
            if total and dest.stat().st_size < total:
                raise IOError(f"truncated download ({dest.stat().st_size} < {total})")
            return
        except Exception as exc:  # network hiccups are the expected failure mode
            last_err = exc
            print(f"    retry {attempt}/3 after {exc}")
    raise RuntimeError(f"download failed for {url}: {last_err}")


def safe_extract(zip_path: Path, dest: Path) -> int:
    """Extract ``zip_path`` into ``dest``, refusing path-traversal entries."""
    count = 0
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise RuntimeError(f"unsafe zip entry: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                out.write(src.read())
            count += 1
    return count


# --------------------------------------------------------------------------- #
# range extraction from a huge remote zip (splits by archive entry prefix)
# --------------------------------------------------------------------------- #
@dataclass
class _Entry:
    name: str
    method: int
    csz: int
    usz: int
    loff: int


def _remote_size(url: str) -> int:
    """Total object size via a one-byte range request (Content-Range)."""
    with _open(url, byte_range=(0, 0), timeout=60) as resp:
        resp.read()
        content_range = resp.headers.get("Content-Range", "")
    if "/" not in content_range:
        raise RuntimeError(f"server did not honour range requests for {url}")
    return int(content_range.rsplit("/", 1)[1])


def _remote_entries(url: str) -> tuple[list[_Entry], int]:
    """Return (entries sorted by local header offset, central directory offset)."""
    size = _remote_size(url)
    # fetch the last 128 KiB to find the EOCD record
    with _open(url, byte_range=(max(0, size - 131072), size - 1), timeout=60) as resp:
        tail = resp.read()
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise RuntimeError("no ZIP end-of-central-directory found")
    *_, n_entries, cd_size, cd_off, _comment = struct.unpack(
        "<IHHHHIIH", tail[eocd:eocd + 22]
    )
    with _open(url, byte_range=(cd_off, cd_off + cd_size - 1), timeout=120) as resp:
        cd = resp.read()
    entries: list[_Entry] = []
    pos = 0
    while pos + 46 <= len(cd) and cd[pos:pos + 4] == b"PK\x01\x02":
        (_sig, _vmb, _vne, _flags, method, _mt, _md, _crc, csz, usz,
         nlen, elen, _clen, _dsk, _iatt, _eatt, loff) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", cd[pos:pos + 46])
        name = cd[pos + 46:pos + 46 + nlen].decode("utf-8", "replace")
        entries.append(_Entry(name, method, csz, usz, loff))
        pos += 46 + nlen + elen + int(_clen)
    entries.sort(key=lambda e: e.loff)
    return entries, cd_off


def extract_remote_prefix(url: str, prefix: str, dest: Path) -> int:
    """Download only the zip entries whose name starts with ``prefix``.

    The chosen entries are written contiguously in the archive, so a single
    HTTP range request fetches the whole case instead of the ~1 GB archive.
    """
    entries, cd_off = _remote_entries(url)
    chosen = [e for e in entries if e.name.startswith(prefix) and not e.name.endswith("/")]
    if not chosen:
        raise RuntimeError(f"no archive entries with prefix {prefix!r}")

    # split the chosen set into runs of consecutive entries (no others in between)
    chosen_ids = {e.name for e in chosen}
    runs: list[list[_Entry]] = []
    current: list[_Entry] = []
    for i, entry in enumerate(entries):
        if entry.name in chosen_ids:
            current.append(entry)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    index_of = {e.name: i for i, e in enumerate(entries)}

    written = 0
    for run in runs:
        start = run[0].loff
        j = index_of[run[-1].name]
        end = entries[j + 1].loff if j + 1 < len(entries) else cd_off
        print(f"    range fetch {start/1e6:.1f}-{end/1e6:.1f} MB "
              f"({(end - start)/1e6:.1f} MB, {len(run)} entries)")
        block = _fetch_range(url, start, end)
        want = {e.name: e for e in run}
        pos = 0
        while pos + 30 <= len(block):
            if block[pos:pos + 4] != b"PK\x03\x04":
                nxt = block.find(b"PK\x03\x04", pos)
                if nxt < 0 or block[pos:pos + 4] == b"PK\x01\x02":
                    break
                pos = nxt
                continue
            (_sig, _vnb, _flags, _method, _mt, _md, _crc, lcsz, _lusz,
             nlen, elen) = struct.unpack("<IHHHHHIIIHH", block[pos:pos + 30])
            name = block[pos + 30:pos + 30 + nlen].decode("utf-8", "replace")
            data_start = pos + 30 + nlen + elen
            entry = want.get(name)
            size = lcsz if lcsz else (entry.csz if entry else 0)
            if entry is None:  # not part of the requested case
                pos = data_start + size
                if block[pos:pos + 4] == b"PK\x07\x08":
                    pos += 16
                continue
            raw = block[data_start:data_start + size]
            data = zlib.decompress(raw, -15) if entry.method == 8 else raw
            target = dest / name[len(prefix):]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            written += 1
            pos = data_start + size
            if block[pos:pos + 4] == b"PK\x07\x08":
                pos += 16
    return written


def _fetch_range(url: str, start: int, end: int, timeout: int = 600) -> bytes:
    """Fetch bytes [start, end) with progress, honouring server max-range sizes."""
    out = bytearray()
    step = 8 << 20  # 8 MiB chunks keep single requests reasonable
    cur = start
    while cur < end:
        stop = min(cur + step, end) - 1
        with _open(url, byte_range=(cur, stop), timeout=timeout) as resp:
            chunk = resp.read()
        out += chunk
        cur += len(chunk)
        if _VERBOSE and (len(out) >> 22) != ((len(out) - len(chunk)) >> 22):
            print(f"\n    fetched {len(out)/1e6:.1f}/{(end - start)/1e6:.1f} MB",
                  end="", flush=True)
        if not chunk:
            break
    if len(out) != end - start:
        raise RuntimeError(f"short range read: {len(out)} != {end - start}")
    return bytes(out)


# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #
def verify(folder: Path) -> dict:
    """Re-read every extracted file with pydicom and summarise the folder."""
    import pydicom

    info = {
        "instances": 0,
        "bytes": 0,
        "failed": [],
        "other_files": [],
        "modalities": {},
        "series": [],
        "pixel_check": "not run",
    }
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        info["bytes"] += path.stat().st_size
        try:
            ds = pydicom.dcmread(path, stop_before_pixels=True, force=True)
            if not getattr(ds, "SOPInstanceUID", None):
                raise ValueError("no SOP instance UID")
        except Exception:
            info["other_files"].append(str(path.relative_to(folder)))
            continue
        info["instances"] += 1
        mod = str(getattr(ds, "Modality", "?"))
        info["modalities"][mod] = info["modalities"].get(mod, 0) + 1
        info["series"].append({
            "SeriesInstanceUID": str(getattr(ds, "SeriesInstanceUID", "")),
            "SeriesDescription": str(getattr(ds, "SeriesDescription", "")),
            "BodyPartExamined": str(getattr(ds, "BodyPartExamined", "")),
            "Rows": int(getattr(ds, "Rows", 0) or 0),
            "Columns": int(getattr(ds, "Columns", 0) or 0),
        })

    # decode one real pixel array per folder to prove image data is intact
    if info["instances"]:
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or str(path.relative_to(folder)) in info["other_files"]:
                continue
            try:
                ds = pydicom.dcmread(path, force=True)
                arr = ds.pixel_array
                info["pixel_check"] = (
                    f"decoded {path.name}: {arr.shape[1]}x{arr.shape[0]} "
                    f"dtype={arr.dtype} min={int(arr.min())} max={int(arr.max())}"
                )
                break
            except Exception as exc:
                info["pixel_check"] = f"pixel decode failed: {exc}"
                break

    # collapse per-instance rows into one line per series
    per_series: dict[str, dict] = {}
    for row in info["series"]:
        key = row["SeriesInstanceUID"] or row["SeriesDescription"]
        slot = per_series.setdefault(key, {**row, "instances": 0})
        slot["instances"] += 1
    info["series"] = list(per_series.values())
    return info


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #
def fetch_dataset(ds: Dataset, out_root: Path, keep_zips: bool) -> str:
    folder = out_root / ds.name
    existing = len(list(folder.rglob("*"))) if folder.exists() else 0
    if existing > 1:
        return f"skip (already present: {existing - 1} files)"

    folder.mkdir(parents=True, exist_ok=True)
    if ds.kind in ("zip", "zenodo_zip"):
        tmp = out_root / f".{ds.name}.zip"
        print(f"  -> {ds.name}: downloading ({ds.modality}, {ds.organ})")
        download(ds.url, tmp, label=ds.name)
        count = safe_extract(tmp, folder)
        if not keep_zips:
            tmp.unlink()
        return f"extracted {count} files"
    if ds.kind == "remote_prefix":
        print(f"  -> {ds.name}: range-extracting {ds.prefix!r} ({ds.modality}, {ds.organ})")
        count = extract_remote_prefix(ds.url, ds.prefix, folder)
        return f"range-extracted {count} files"
    raise ValueError(f"unknown kind {ds.kind}")


def write_inventory(rows: list[tuple[Dataset, dict]], path: Path) -> None:
    lines = [
        "# Public DICOM datasets (downloaded)",
        "",
        "Produced by `python scripts/download_public_dicom.py`. Every row was "
        "re-read with pydicom after download — see the checks below.",
        "",
        "| Folder | Organ | Modality | Instances | Size | Series / description | Source (license) |",
        "|---|---|---|---|---|---|---|",
    ]
    for ds, info in rows:
        series = "<br>".join(
            f"{s['SeriesDescription'] or 'series'} "
            f"({s['instances']} × {s['Rows']}×{s['Columns']}"
            + (f", {s['BodyPartExamined']}" if s["BodyPartExamined"] else "") + ")"
            for s in info["series"]
        ) or "-"
        lines.append(
            f"| `{ds.name}` | {ds.organ} | {info['modalities'] and ', '.join(info['modalities']) or ds.modality} "
            f"| {info['instances']} | {info['bytes']/1e6:.1f} MB | {series} "
            f"| {ds.source} ({ds.license}) |"
        )
    lines += ["", "## Verification", ""]
    for ds, info in rows:
        lines.append(f"- `{ds.name}` — pixel check: {info['pixel_check']}")
        if info["other_files"]:
            lines.append(
                f"  - non-DICOM companion files ({len(info['other_files'])}): "
                + ", ".join(f"`{n}`" for n in info["other_files"][:5])
                + (" …" if len(info["other_files"]) > 5 else "")
            )
        failed = info.get("failed")
        if failed:
            lines.append(f"  - unreadable instances: {failed}")
    lines += [
        "",
        "Research / education use only — respect each source's licence and do "
        "not redistribute clinical data.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="data", help="output root (default: data)")
    parser.add_argument("--only", action="append", default=[],
                        help="download only this dataset name (repeatable)")
    parser.add_argument("--jobs", type=int, default=4, help="parallel downloads")
    parser.add_argument("--list", action="store_true", help="print the manifest and exit")
    parser.add_argument("--force", action="store_true", help="re-download even if present")
    parser.add_argument("--keep-zips", action="store_true", help="keep downloaded .zip files")
    parser.add_argument("--no-verify", action="store_true", help="skip the pydicom re-read")
    args = parser.parse_args()

    wanted = [d for d in DATASETS if not args.only or d.name in args.only]
    if args.only:
        unknown = set(args.only) - {d.name for d in DATASETS}
        if unknown:
            parser.error(f"unknown dataset(s): {sorted(unknown)}")
    global _VERBOSE
    _VERBOSE = args.jobs == 1
    if args.list:
        for d in wanted:
            print(f"{d.name:36s} {d.modality:3s} {d.organ:20s} {d.kind:14s} {d.url}")
        return 0

    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    if args.force:
        for d in wanted:
            import shutil
            shutil.rmtree(out_root / d.name, ignore_errors=True)

    print(f"downloading {len(wanted)} dataset(s) into {out_root}/ "
          f"({args.jobs} parallel{'s' if args.jobs > 1 else ''})")
    results: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {
            pool.submit(fetch_dataset, d, out_root, args.keep_zips): d for d in wanted
        }
        for fut in as_completed(futures):
            ds = futures[fut]
            try:
                results[ds.name] = fut.result()
            except Exception as exc:
                results[ds.name] = f"FAILED: {exc}"
            print(f"[{results[ds.name]}] {ds.name} ({ds.organ}, {ds.modality})")

    failed = {k: v for k, v in results.items() if v.startswith("FAILED")}
    if failed:
        print("\nfailures:")
        for name, err in failed.items():
            print(f"  {name}: {err}")

    if args.no_verify:
        return 1 if failed else 0

    print("\nverifying with pydicom …")
    rows: list[tuple[Dataset, dict]] = []
    for ds in wanted:
        folder = out_root / ds.name
        if not folder.exists():
            continue
        info = verify(folder)
        rows.append((ds, info))
        series_bits = ", ".join(
            f"{s['instances']}×{s['SeriesDescription'] or 'series'}" for s in info["series"]
        )
        print(f"  {ds.name:36s} {info['instances']:4d} instances  "
              f"{info['bytes']/1e6:7.1f} MB  {series_bits}")

    inventory = Path(args.out) / "DATASETS.md"
    write_inventory(rows, inventory)
    print(f"\ninventory written to {inventory}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())