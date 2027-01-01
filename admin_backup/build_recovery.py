"""Build the offline Windows recovery ZIP from the four pinned, unmodified vendor archives."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent


def get(url):
    if not url.startswith("https://"):
        raise ValueError("https required")
    with urlopen(url, timeout=120) as response:
        return response.read()


def source(cache, name, info, download):
    path = cache / ("wheels" if name.endswith(".whl") else "") / name
    if download and not path.exists():
        if "pypi" in info:
            files = json.loads(get(info["pypi"]))["urls"]
            item, = (f for f in files if f["filename"] == name and not f["yanked"])
            data = get(item["url"])
        else:
            data = get(info["url"])
        if sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if sha256(path.read_bytes()).hexdigest() != info["sha256"]:
        raise ValueError(name)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if any(x.resolve().is_relative_to(HERE.parent) for x in (args.output, args.cache)):
        parser.error("Use a cache and distribution path outside the checkout.")
    lock = json.loads((HERE / "windows-lock.json").read_bytes())
    vendors = [source(args.cache, n, v, args.download) for n, v in lock.items()]
    with ZipFile(args.output, "x", compression=ZIP_DEFLATED) as archive:
        members = set()

        def put(name, data):
            path = PurePosixPath(name)
            if (path.is_absolute() or ".." in path.parts or ":" in name or "\\" in name
                    or name.lower() in members):
                raise ValueError("invalid archive member")
            members.add(name.lower())
            archive.writestr(name, data)

        for vendor in vendors:
            dest = "runtime/" if vendor.suffix == ".zip" else "runtime/packages/"
            with ZipFile(vendor) as z:
                for obj in z.infolist():
                    if not obj.is_dir() and not obj.filename.endswith("._pth"):
                        put(dest + obj.filename, z.read(obj))
        put("runtime/python314._pth", b"python314.zip\r\n.\r\npackages\r\n..\\app\r\n")
        put("app/restore.py", (HERE / "restore.py").read_bytes())
        put("app/windows-lock.json", (HERE / "windows-lock.json").read_bytes())
        put("restore.cmd", (HERE / "restore.cmd").read_text("ascii").replace("\n", "\r\n").encode())
        put("復元の手順.txt", (HERE / "restore.txt").read_text("utf-8").replace("\n", "\r\n").encode("utf-8-sig"))
    with ZipFile(args.output) as z:
        if z.testzip() is not None:
            raise ValueError("archive verification failed")
    print(sha256(args.output.read_bytes()).hexdigest(), args.output.name)


if __name__ == "__main__":
    main()
