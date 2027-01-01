"""Build a private, self-contained Windows x64 kit. No user credentials in source."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]


def download(url):
    if not url.startswith("https://"):
        raise ValueError("HTTPS required")
    with urlopen(url, timeout=150) as response:
        return response.read()


def resolve(cache, name, info, fetch):
    path = cache / ("wheels" if name.endswith(".whl") else "") / name
    if not path.is_file() and fetch:
        if "pypi" in info:
            meta = json.loads(download(info["pypi"]))
            item, = [item for item in meta["urls"] if item["filename"] == name and not item["yanked"]]
            url = item["url"]
        else:
            url = info["url"]
        data = download(url)
        if sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(f"Download verification failed for {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if sha256(path.read_bytes()).hexdigest() != info["sha256"]:
        raise ValueError(f"Archive verification failed for {name}")
    return path


def profile_bytes(profile):
    data = json.loads(profile.read_bytes())
    if (set(data) != {"project", "folder", "public_key"}
            or not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co", data["project"])
            or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", data["public_key"])
            or not re.fullmatch(r"[A-Za-z0-9_-]{10,150}", data["folder"])):
        raise ValueError("Expected the Supabase endpoint, publishable key and dedicated folder ID only")
    return json.dumps(data).encode()


def bundle(out, deps, profile):
    def put(name, data):
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
                or name in out.NameToInfo):
            raise ValueError("Invalid archive member")
        out.writestr(name, data)

    for path in deps:
        if path.suffix == ".txt":
            put("tools/" + path.name, path.read_bytes())
            continue
        with ZipFile(path) as vendor:
            if path.name.startswith(("rclone-", "restic_")):
                exe, = [p for p in vendor.namelist() if p.endswith(".exe")]
                tool = "rclone" if path.name.startswith("rclone-") else "restic"
                put("tools/" + tool + ".exe", vendor.read(exe))
                continue
            prefix = "runtime/packages/" if path.suffix == ".whl" else "runtime/"
            for entry in vendor.infolist():
                if not entry.is_dir() and not entry.filename.endswith("._pth"):
                    put(prefix + entry.filename, vendor.read(entry))
    # Windows embeddable Python uses this isolated search path, independent of system Python.
    put("runtime/python314._pth", b"python314.zip\r\n.\r\npackages\r\n..\\app\r\n")
    for name in ("__init__.py", "__main__.py", "backup.py", "files.py", "repository.py",
                 "review.py", "review.sql", "source.py", "windows.py"):
        put("app/bunken_backup/" + name, (SOURCE / "bunken_backup" / name).read_bytes())
    put("app/drive-profile.json", profile)
    put("app/windows-lock.json", (HERE / "windows-lock.json").read_bytes())
    put("bunken.cmd", (HERE / "bunken.cmd").read_text(encoding="ascii").replace("\n", "\r\n").encode())
    put("使い方.html", (HERE / "guide.html").read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if any(p.resolve().is_relative_to(SOURCE) for p in [args.profile, args.output, args.cache]):
        parser.error("Keep private distribution files and the download cache outside the repository.")
    profile = profile_bytes(args.profile)
    lock = json.loads((HERE / "windows-lock.json").read_bytes())
    deps = [resolve(args.cache, name, value, args.download) for name, value in lock.items()]
    with ZipFile(args.output, "x", compression=ZIP_DEFLATED, compresslevel=6) as out:
        bundle(out, deps, profile)
    with ZipFile(args.output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Archive test failed")
    print("SHA-256", sha256(args.output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
