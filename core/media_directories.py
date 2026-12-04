"""Desktop media folder selection for the local workbench."""

import base64
import json
import os
from pathlib import Path
import subprocess
import threading


KINDS = ("assets", "deliveries")
PICKER_LOCK = threading.Lock()


def load(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("媒体文件夹设置格式有误，请检查本机设置文件。")
    for kind, selection in data.items():
        if (kind not in KINDS or not isinstance(selection, dict)
                or not isinstance(selection.get("path"), str) or not Path(selection["path"]).is_absolute()
                or not all(type(selection.get(field)) is int for field in ("device", "inode"))):
            raise ValueError("媒体文件夹设置格式有误，请检查本机设置文件。")
    return data


def overlap(left, right):
    return left.is_relative_to(right) or right.is_relative_to(left)


def identify(path):
    stat = path.stat()
    return {"path": str(path), "device": stat.st_dev, "inode": stat.st_ino}


def selection(value, protected):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写电脑上的完整文件夹路径。")
    supplied = value.strip()
    if supplied.startswith('"') and supplied.endswith('"'):
        supplied = supplied[1:-1]
    path = Path(supplied)
    if not path.is_absolute() or path.drive.startswith("\\\\") or not path.name or "\x00" in supplied:
        raise ValueError("请选择电脑上的文件夹，或粘贴带盘符的完整路径。")
    normalized = path.resolve()
    if not normalized.is_dir() or normalized != path:
        raise ValueError("文件夹不存在，或通过链接指到了其他位置。请选择实际文件夹。")
    if any(overlap(normalized, reserved) for reserved in protected if reserved is not None):
        raise ValueError("原素材库和成片库须使用独立目录，并与工作台程序和知识库分开。")
    return identify(normalized)


def available(path, saved=None):
    try:
        return path.is_dir() and path.resolve() == path and (saved is None or identify(path) == saved)
    except (OSError, ValueError, RuntimeError):
        return False


def pick_windows(start):
    if os.name != "nt":
        raise ValueError("当前系统无法打开 Windows 文件夹选择，请直接粘贴电脑上的路径。")
    if not PICKER_LOCK.acquire(blocking=False):
        raise ValueError("已有一个文件夹选择窗口，请完成选择或关闭它。")
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择工作台的本机文件夹'
$dialog.ShowNewFolderButton = $false
if ([IO.Directory]::Exists($env:WORKBENCH_FOLDER_START)) { $dialog.SelectedPath = $env:WORKBENCH_FOLDER_START }
try {
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Write($dialog.SelectedPath) }
} finally { $dialog.Dispose() }
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    program = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(program), "-NoProfile", "-NoLogo", "-STA", "-EncodedCommand", encoded],
                                check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                env={**os.environ, "WORKBENCH_FOLDER_START": str(start)})
        return result.stdout.decode("utf-8-sig").strip() or None
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise ValueError("文件夹选择无法打开，请直接粘贴电脑上的路径。") from error
    finally:
        PICKER_LOCK.release()
