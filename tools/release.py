"""Build a source archive and an offline Windows x64 distribution."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = "python-3.14.5-embed-amd64.zip"
RUNTIME_SHA = "ba6bd811c4eedb19195cf275770ef127e893d63701e24152606e2cb76f6d876a"
FOLDERS = ("core", "mobile", "adapters", "docs", "skills", "integration", "tools")
ROOT_FILES = ("README.md", "LICENSE", ".gitignore", "start.py", "Start.cmd")
TEXT_TYPES = {".py", ".md", ".js", ".css", ".json", ".html", ".yml", ".txt", ".mjs", ".yaml"}
PUBLIC_IMAGES = {Path("docs/images/wechat-bubaixueai.jpg")} | {
    Path(f"core/static/editing-previews/{number:02d}.jpg") for number in range(1, 7)
}


def project_files():
    paths = [ROOT / name for name in ROOT_FILES]
    for folder in FOLDERS:
        for p in sorted((ROOT / folder).rglob("*")):
            if not p.is_file():
                continue
            relative = p.relative_to(ROOT)
            if p.is_symlink() or any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if (p.suffix not in TEXT_TYPES and relative not in PUBLIC_IMAGES) or p.name == "workbench.json":
                raise ValueError(f"意外的发布文件，请先检查 {relative}")
            paths.append(p)
    return paths


def add_runtime(archive, runtime):
    with zipfile.ZipFile(runtime) as embedded:
        for entry in embedded.infolist():
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("运行包文件名无效")
            content = embedded.read(entry)
            if entry.filename.endswith("._pth"):
                content += b"\n..\n../core\n"
            archive.writestr("student-workbench/runtime/" + entry.filename, content)


def main():
    parser = argparse.ArgumentParser(description="从已审查源码构建发布包")
    parser.add_argument("--runtime", required=True, type=Path, help=RUNTIME)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.runtime.read_bytes()).hexdigest() != RUNTIME_SHA:
        raise SystemExit("Python 嵌入包校验不符。请核对 README 中的官方版本。")
    args.out.mkdir(parents=True, exist_ok=True)
    paths = project_files()
    for filename, with_runtime in (("student-workbench-source.zip", False), ("student-workbench-windows-x64.zip", True)):
        target = args.out / filename
        draft = target.with_suffix(".partial")
        try:
            with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for p in paths:
                    archive.write(p, "student-workbench/" + p.relative_to(ROOT).as_posix())
                if with_runtime:
                    add_runtime(archive, args.runtime)
            with zipfile.ZipFile(draft) as archive:
                if archive.testzip() is not None:
                    raise ValueError("压缩包校验失败")
            draft.replace(target)
        finally:
            draft.unlink(missing_ok=True)
        print(filename, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
