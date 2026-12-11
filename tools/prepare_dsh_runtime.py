"""Stage the Windows x64 runtime for the DSH Desktop distribution."""

import argparse
import hashlib
from pathlib import Path
import zipfile

from release import RUNTIME, RUNTIME_SHA


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "runtime-dsh" / "win32-x64"
# The hosted server uses local HTTP, Unicode, and Windows filesystem APIs.
FILES = (
    "LICENSE.txt", "python.exe", "python314.dll", "python314.zip", "python314._pth",
    "vcruntime140.dll", "vcruntime140_1.dll", "select.pyd", "_socket.pyd", "_queue.pyd",
    "unicodedata.pyd", "_ctypes.pyd", "libffi-8.dll", "_uuid.pyd",
)


def main():
    parser = argparse.ArgumentParser(description="准备不白自媒体工作台的 Windows x64 发行运行时")
    parser.add_argument("--runtime", required=True, type=Path, help=RUNTIME)
    args = parser.parse_args()
    if hashlib.sha256(args.runtime.read_bytes()).hexdigest() != RUNTIME_SHA:
        raise SystemExit(f"{RUNTIME} 的 SHA-256 校验不符。")
    TARGET.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.runtime) as source:
        for name in FILES:
            content = source.read(name)
            if name == "python314._pth":
                content += b"\n../..\n../../core\n"
            (TARGET / name).write_bytes(content)
    print(f"已准备 Python 3.14.5 Windows x64 运行时：{TARGET}")


if __name__ == "__main__":
    main()
