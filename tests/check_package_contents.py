"""Check release artifacts against the exact tracked public source (no extraction)."""
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from zipfile import ZipFile

SDIST_METADATA = {"PKG-INFO", "setup.cfg"} | {
    "twinlane.egg-info/" + name for name in (
        "PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt", "top_level.txt"
    )
}
WHEEL_METADATA = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", "top_level.txt"}


def verify(kind, version, members, tracked, get_source):
    seen = set()
    for name, read in members:
        parts = name.split("/")
        if name in seen or any(part in ("", ".", "..") for part in parts) or "\\" in name:
            raise ValueError("duplicate or unsafe archived path: " + name)
        seen.add(name)
        if kind == "sdist":
            if parts[0] != "twinlane-" + version or len(parts) < 2:
                raise ValueError("unexpected sdist prefix: " + name)
            source = "/".join(parts[1:])
            if source in SDIST_METADATA:
                continue
        else:
            source = name
            if parts[0] == "twinlane-" + version + ".dist-info":
                metadata = "/".join(parts[1:])
                if metadata in WHEEL_METADATA:
                    continue
                if metadata == "licenses/LICENSE":
                    source = "LICENSE"
            elif parts[0] != "twinlane":
                raise ValueError("unexpected wheel directory: " + name)
        if source not in tracked or get_source(source) != read():
            raise ValueError("archived file is missing from or differs from tracked source: " + name)


def sdist_members(archive):
    for member in archive:
        if not member.isdir():
            if not member.isfile():
                raise ValueError("non-regular sdist member: " + member.name)
            yield member.name, lambda: archive.extractfile(member).read()


def wheel_members(archive):
    for member in archive.infolist():
        if not member.is_dir():
            kind = stat.S_IFMT(member.external_attr >> 16)
            if kind not in (0, stat.S_IFREG):
                raise ValueError("non-regular wheel member: " + member.filename)
            yield member.filename, lambda: archive.read(member)


def main(version, folder):
    def git(*args):
        return subprocess.check_output(["git", *args])

    tracked = {name.decode("utf-8") for name in git("ls-tree", "-r", "--name-only", "-z", "HEAD").split(b"\0") if name}

    def source(path):
        return git("show", "HEAD:" + path)

    with tarfile.open(folder / ("twinlane-" + version + ".tar.gz"), "r:gz") as archive:
        verify("sdist", version, sdist_members(archive), tracked, source)
    with ZipFile(folder / ("twinlane-" + version + "-py3-none-any.whl")) as archive:
        verify("wheel", version, wheel_members(archive), tracked, source)
    print("Package content verified against tracked public source (sdist and wheel).")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
