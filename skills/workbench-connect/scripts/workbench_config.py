"""Create and check a private local workbench configuration using Python's standard library."""

import argparse
from itertools import combinations
import json
import os
from pathlib import Path, PureWindowsPath
import sys
from tempfile import NamedTemporaryFile


EXAMPLE = {
    "schemaVersion": 1,
    "displayName": "我的一人公司工作台",
    "vaultDir": "./data/vault",
    "projectDir": "01-Projects/我的一人公司",
    "mediaDir": "./data/media",
    "port": 18646,
    "dsh": {"enabled": False},
}
DSH_OPTIONS = {
    "bridgePort": "bridge-port",
    "groupName": "group-name",
    "stateFile": "state-file",
    "exePath": "exe-path",
}


def nonempty_text(value, label):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{label} 必须填写有效文字。")
    return value.strip()


def local_path(value, config_dir, label):
    value = nonempty_text(value, label)
    windows = PureWindowsPath(value)
    if windows.drive and not windows.root:
        raise ValueError(f"{label} 请使用完整路径或相对配置文件的路径。")
    if windows.root and not windows.drive and value.startswith("\\"):
        raise ValueError(f"{label} 请使用包含盘符的完整路径。")
    path = Path(value).expanduser()
    return (config_dir / path).resolve()


def project_path(value, vault):
    value = nonempty_text(value, "projectDir")
    relative = PureWindowsPath(value)
    if relative.anchor or not relative.parts or any(part.startswith(".") or ":" in part for part in relative.parts):
        raise ValueError("projectDir 必须是业务知识库内的相对路径。")
    project = vault.joinpath(*relative.parts).resolve()
    if project == vault or not project.is_relative_to(vault):
        raise ValueError("projectDir 必须位于业务知识库内。")
    return project


def check_port(port, label):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f"{label} 必须是 1 到 65535 之间的整数。")


def inspect_config(data, config_path):
    if not isinstance(data, dict) or type(data.get("schemaVersion")) is not int or data["schemaVersion"] != 1:
        raise ValueError("配置文件须是 schemaVersion 为 1 的 JSON 对象。")
    config_dir = config_path.resolve().parent
    name = nonempty_text(data.get("displayName", "一人公司工作台"), "displayName")
    if len(name) > 60 or any(ord(char) < 32 for char in name):
        raise ValueError("displayName 请使用 1 到 60 个字符的单行名称。")
    port = data.get("port", EXAMPLE["port"])
    check_port(port, "port")
    mobile_port = data.get("mobilePort", 18648)
    check_port(mobile_port, "mobilePort")
    if mobile_port == port:
        raise ValueError("工作台和手机入口请使用不同的端口。")
    seed_demo = data.get("seedDemo", True)
    if type(seed_demo) is not bool:
        raise ValueError("seedDemo 必须为 true 或 false。")
    vault = local_path(data.get("vaultDir", "workspace/project-vault"), config_dir, "vaultDir")
    media = local_path(data.get("mediaDir", "workspace/media"), config_dir, "mediaDir")
    project = project_path(data.get("projectDir", "01-Projects/一人公司"), vault)
    personal_value = data.get("personalVaultDir")
    personal = local_path(personal_value, config_dir, "personalVaultDir") if personal_value is not None else None
    roots = [path for path in (vault, media, personal) if path is not None]
    if any(left.is_relative_to(right) or right.is_relative_to(left) for left, right in combinations(roots, 2)):
        raise ValueError("业务知识库、个人知识库和媒体库请使用三个独立的目录。")
    if any(project.is_relative_to(vault / name) for name in ("00-Inbox", "01-Projects/每天写点什么")):
        raise ValueError("项目目录请和收件箱、随写目录分开。")
    for path, label in [(vault, "业务知识库"), (media, "素材库"), (project, "项目目录"), (personal, "个人知识库")]:
        if path is not None and path.exists() and not path.is_dir():
            raise ValueError(f"{label}已被同名文件占用，请调整配置路径。")

    warnings = []
    for path, label in [(vault, "业务知识库"), (media, "素材库"), (project, "项目目录")]:
        if not path.exists():
            warnings.append(f"{label}尚不存在。使用新目录时可由工作台初始化，复用旧资料时请核对路径。")
    if project.is_dir() and not (project / "00-首页.md").is_file():
        warnings.append("项目目录没有 00-首页.md。首次初始化可补齐模板；接入已有项目时请核对文件布局。")
    if personal is not None and not personal.is_dir():
        warnings.append("个人库尚未建立。使用新目录时可由工作台初始化，接入既有个人库时请核对路径。")

    dsh = data.get("dsh", {})
    if not isinstance(dsh, dict) or type(dsh.get("enabled", False)) is not bool:
        raise ValueError("dsh 必须是 JSON 对象，dsh.enabled 必须为 true 或 false。")
    room = dsh.get("groupName", "")
    if not isinstance(room, str):
        raise ValueError("dsh.groupName 必须是文字。")
    bridge_port = dsh.get("bridgePort", 18647)
    check_port(bridge_port, "dsh.bridgePort")
    if bridge_port in (port, mobile_port, 8847):
        raise ValueError("DSH 桥接请使用独立端口，并避开旧版默认端口 8847。")
    for field in ("stateFile", "exePath"):
        value = dsh.get(field)
        if value is not None and not local_path(value, config_dir, f"dsh.{field}").is_file():
            warnings.append(f"dsh.{field} 指向的文件尚不可用，请在启用自动交接前检查。")
    if dsh.get("enabled", False):
        nonempty_text(room, "已启用 DSH，dsh.groupName")
        warnings.append("已选择 DSH 接入。预检只核对本地配置，仍需验证兼容桥接服务和学员自己的岗位。")
    return {"ok": True, "handoffMode": "dsh" if dsh.get("enabled", False) else "manual", "warnings": warnings}


def read_config(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ValueError(f"配置文件第 {error.lineno} 行、第 {error.colno} 列 JSON 格式有误。") from error


def write_new_config(destination, data):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", dir=destination.parent, encoding="utf-8", newline="\n", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        if os.name == "nt":
            temp.rename(destination)
        else:
            os.link(temp, destination)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def init_config(arguments, destination):
    data = {
        "schemaVersion": EXAMPLE["schemaVersion"],
        "displayName": arguments.name,
        "vaultDir": arguments.vault,
        "projectDir": arguments.project,
        "mediaDir": arguments.media,
        "port": arguments.port,
        "dsh": {"enabled": arguments.enable_dsh},
    }
    if arguments.personal_vault is not None:
        data["personalVaultDir"] = arguments.personal_vault
    if arguments.mobile_port is not None:
        data["mobilePort"] = arguments.mobile_port
    if arguments.no_demo:
        data["seedDemo"] = False
    for field in DSH_OPTIONS:
        value = getattr(arguments, "dsh_" + field)
        if value is not None:
            if not arguments.enable_dsh:
                raise ValueError("填写 DSH 配置时请同时明确启用 --enable-dsh。")
            data["dsh"][field] = value
    report = inspect_config(data, destination)
    if arguments.dry_run:
        report.update(action="preview", proposedConfig=data, destinationExists=destination.exists())
        return report
    try:
        write_new_config(destination, data)
    except FileExistsError:
        if read_config(destination) != data:
            raise ValueError("目标配置已存在且内容不同。请保留原配置，再编辑或另存新文件。") from None
        report["action"] = "already-current"
    else:
        report["action"] = "created"
    return report


def parse_arguments():
    parser = argparse.ArgumentParser(description="初始化或预检学员工作台的本机 JSON 配置。")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "validate"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--config", required=True, type=Path)
        if command == "validate":
            continue
        subparser.add_argument("--dry-run", action="store_true")
        subparser.add_argument("--name", default=EXAMPLE["displayName"])
        subparser.add_argument("--vault", default=EXAMPLE["vaultDir"])
        subparser.add_argument("--project", default=EXAMPLE["projectDir"])
        subparser.add_argument("--media", default=EXAMPLE["mediaDir"])
        subparser.add_argument("--personal-vault")
        subparser.add_argument("--port", default=EXAMPLE["port"], type=int)
        subparser.add_argument("--mobile-port", type=int)
        subparser.add_argument("--no-demo", action="store_true", help="为已有业务知识库关闭演示资料初始化。")
        subparser.add_argument("--enable-dsh", action="store_true")
        for field, option in DSH_OPTIONS.items():
            subparser.add_argument("--dsh-" + option, dest="dsh_" + field, type=int if field == "bridgePort" else str)
    return parser.parse_args()


def main():
    arguments = parse_arguments()
    path = arguments.config.expanduser().absolute()
    try:
        if arguments.command == "init":
            report = init_config(arguments, path)
        else:
            report = inspect_config(read_config(path), path)
    except (ValueError, OSError, RuntimeError) as error:
        message = error.strerror if isinstance(error, OSError) else str(error)
        print(json.dumps({"ok": False, "error": message}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
