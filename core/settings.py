"""Local workspace configuration for the desktop application."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class Workspace:
    path: Path
    name: str
    vault: Path
    project: Path
    personal: Path | None
    media: Path
    state: Path
    port: int
    phone_port: int
    demo: bool
    dsh_enabled: bool
    dsh_room: str
    dsh_state: Path | None
    dsh_app: Path | None
    dsh_url: str
    dsh_key: Path | None


def load_workspace(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or data.get('schemaVersion') != 1:
        raise ValueError('工作台配置需要 schemaVersion 1。')

    def local_path(values, key, default=None):
        value = values.get(key, default)
        if value is None:
            if default is None:
                return None
            raise ValueError(f'{key} 需要有效目录或文件路径。')
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'{key} 需要有效目录或文件路径。')
        return (path.parent / Path(value).expanduser()).resolve()

    def number(key, default):
        value = data.get(key, default)
        if type(value) is not int or not 1 <= value <= 65535:
            raise ValueError(f'{key} 需要 1–65535 之间的整数。')
        return value

    name = data.get('displayName', '一人公司工作台')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError('displayName 需要 1–60 个字符。')
    project_value = data.get('projectDir', '01-Projects/一人公司')
    project = Path(project_value) if isinstance(project_value, str) else Path()
    if not project.parts or project.drive or project.root or any(part.startswith('.') or ':' in part for part in project.parts):
        raise ValueError('projectDir 需要项目知识库内的相对路径。')
    vault = local_path(data, 'vaultDir', 'workspace/project-vault')
    personal = local_path(data, 'personalVaultDir')
    media = local_path(data, 'mediaDir', 'workspace/media')
    roots = [root for root in (vault, personal, media) if root is not None]
    if any(left.is_relative_to(right) for left in roots for right in roots if left is not right):
        raise ValueError('项目知识库、个人知识库和媒体库需要三个独立目录。')
    if any((vault / project).is_relative_to(vault / directory) for directory in ('00-Inbox', '01-Projects/每天写点什么')):
        raise ValueError('项目目录需要与收件箱、随写目录分开。')
    port, phone_port = number('port', 18646), number('mobilePort', 18648)
    if port == phone_port:
        raise ValueError('桌面与手机端口需要不同。')

    dsh = data.get('dsh', {})
    if not isinstance(dsh, dict) or type(dsh.get('enabled', False)) is not bool:
        raise ValueError('dsh.enabled 需要 true 或 false。')
    enabled = dsh.get('enabled', False)
    room = dsh.get('groupName', '')
    if not isinstance(room, str):
        raise ValueError('dsh.groupName 需要字符串。')
    dsh_state = local_path(dsh, 'stateFile')
    if enabled and dsh_state is None and os.environ.get('APPDATA'):
        dsh_state = (Path(os.environ['APPDATA']) / 'dsh-desktop/harness/bot/state.json').resolve()
    if enabled and not room.strip():
        raise ValueError('启用 DSH 需要填自己的工作群名称。')
    bridge_port = dsh.get('bridgePort', 18647)
    if (type(bridge_port) is not int or not 1 <= bridge_port <= 65535
            or bridge_port in (port, phone_port, 8847)):
        raise ValueError('dsh.bridgePort 需要填独立的 1–65535 端口。')
    demo = data.get('seedDemo', True)
    if type(demo) is not bool:
        raise ValueError('seedDemo 需要 true 或 false。')
    state = path.parent / '.state'
    return Workspace(path, name.strip(), vault, project, personal, media, state, port, phone_port,
                     demo, enabled, room.strip(), dsh_state, local_path(dsh, 'exePath'),
                     f'http://127.0.0.1:{bridge_port}', state / 'bridge.key')


def command_line():
    parser = argparse.ArgumentParser(description='启动一人公司工作台')
    parser.add_argument('--config', required=True, help='本机 JSON 配置文件')
    parser.add_argument('--init-only', action='store_true', help='初始化本地工作区后退出')
    parser.add_argument('--dsh-hosted', action='store_true', help='通过 DSH Desktop 认证界面访问')
    args = parser.parse_args()
    try:
        return load_workspace(args.config), args.init_only, args.dsh_hosted
    except (OSError, ValueError) as error:
        parser.exit(2, f'无法读取工作台配置：{error}\n')
