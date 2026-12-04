"""Employee labels and DS Bot identities scoped to a single workbench profile."""

from collections import Counter
import json
import os
from pathlib import Path


def rows(value):
    if isinstance(value, dict):
        return [dict(item, id=item.get('id', key)) for key, item in value.items() if isinstance(item, dict)]
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def identity(item):
    value = item.get('id')
    return value if isinstance(value, str) and 0 < len(value) <= 160 else None


def members(room):
    values = room.get('members')
    if not isinstance(values, list):
        return set()
    candidates = [member if isinstance(member, str) else member.get('botId')
                  for member in values if isinstance(member, (str, dict))]
    return {candidate for candidate in candidates if isinstance(candidate, str)}


def profile_path(s):
    return s.STATE / f'roles-{s.CONFIG_ID}.json'


def profile(s):
    try:
        saved = json.loads(profile_path(s).read_text(encoding='utf-8-sig'))
        if (isinstance(saved, dict) and isinstance(saved.get('roles', {}), dict)
                and all(isinstance(entry, dict) for entry in saved.get('roles', {}).values())
                and (saved.get('roomId') is None or isinstance(saved['roomId'], str))):
            return saved
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    return {'unreadable': True}


def current_roster(s, scan):
    path = s.BOT_STATE
    if path is None and scan and os.environ.get('APPDATA'):
        path = Path(os.environ['APPDATA']) / 'dsh-desktop/harness/bot/state.json'
    if path is None:
        return {}, '未找到本机 DS Bot 设置。'
    try:
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict):
        return {}, '无法读取本机 DS Bot 名单。请先在 DS Bot 创建工作群并设置岗位工作目录。'
    return raw, ''


def valid_id_map(items):
    counts = Counter(identity(item) for item in items)
    return {identity(item):item for item in items if identity(item) and counts[identity(item)] == 1}


def in_vault(s, bot):
    try:
        return isinstance(bot.get('workDir'), str) and Path(bot['workDir']).is_absolute() and Path(bot['workDir']).resolve() == s.VAULT
    except (OSError, ValueError):
        return False


def directory(s, saved=None, *, scan=False, room_id=None, choose_unique=False):
    saved = profile(s) if saved is None else saved
    if scan or s.CONFIG.dsh_enabled or saved.get('roomId'):
        raw, issue = current_roster(s, scan or bool(saved.get('roomId')))
    else:
        raw, issue = {}, '尚未同步 DS Bot。'
    bots = {key:bot for key, bot in valid_id_map(rows(raw.get('bots'))).items() if in_vault(s, bot)}
    groups = {key:room for key, room in valid_id_map(rows(raw.get('rooms'))).items()
              if isinstance(room.get('name'), str) and room['name']
              and (not s.CONFIG.dsh_room or room['name'] == s.CONFIG.dsh_room)
              and members(room).intersection(bots)}

    chosen_id = room_id if room_id is not None else saved.get('roomId')
    if (not chosen_id or choose_unique and chosen_id not in groups) and len(groups) == 1:
        chosen_id = next(iter(groups))
    room = None if saved.get('unreadable') else groups.get(chosen_id)
    candidates = {key:bot for key, bot in bots.items() if room and key in members(room)}
    settings = saved.get('roles', {})
    explicit = {role:entry['botId'] for role, entry in settings.items()
                if role in s.ROLES and isinstance(entry, dict) and isinstance(entry.get('botId'), str)}
    reserved = Counter(key for key in explicit.values() if key)
    matches = dict.fromkeys(s.ROLES)
    for role in matches:
        if role in explicit:
            key = explicit[role]
            matches[role] = candidates.get(key) if reserved[key] == 1 else None
            continue
        named = [bot for bot in candidates.values() if bot.get('name') == role]
        if len(named) == 1 and identity(named[0]) not in reserved:
            matches[role] = named[0]
    if saved.get('unreadable'):
        issue = '本机岗位配置无法读取，暂不能派单。'
    elif not issue and not room:
        issue = ('有多个符合条件的工作群，请选定一个。' if groups
                 else '未找到同时匹配工作群和本项目知识库的成员。')
    elif room:
        issue = ''
    return saved, room, groups, candidates, matches, issue


def display_name(saved, role):
    entry = saved.get('roles', {}).get(role)
    label = entry.get('name') if isinstance(entry, dict) else None
    return label if isinstance(label, str) and label else role


def view(s, *, scan=False, selected=None):
    saved, room, groups, candidates, matches, issue = directory(s, scan=scan, room_id=selected)
    roles = []
    for role, note in s.ROLES.items():
        bot = matches[role]
        entry = saved.get('roles', {}).get(role)
        roles.append({'id':role, 'name':display_name(saved, role), 'connected':bot is not None,
                      'inGroup':bot is not None, 'botId':identity(bot) if bot else None,
                      'botName':bot.get('name') if bot else None,
                      'mapping':entry.get('botId') if isinstance(entry, dict) else None,
                      'path':(s.PROJECT / '岗位说明书' / note).as_posix()})
    return {'roles':roles, 'enabled':s.CONFIG.dsh_enabled, 'matched':any(role['connected'] for role in roles),
            'group':room.get('name') if room else None, 'groupId':identity(room) if room else None,
            'groupChoices':[{'id':key,'name':group['name']} for key, group in groups.items()],
            'candidates':[{'id':key,'name':str(bot.get('name') or key)} for key, bot in candidates.items()],
            'issue':issue, 'appAvailable':bool(s.CONFIG.dsh_enabled and s.DSH and s.DSH.is_file())}


def sync(s, data):
    requested = data.get('groupId')
    if requested is not None and not isinstance(requested, str):
        raise ValueError('请选择 DS Bot 工作群。')
    with s.LOCK:
        saved, room, groups, _, matches, _ = directory(s, scan=True, room_id=requested, choose_unique=not requested)
        if saved.get('unreadable'):
            raise ValueError('本机岗位配置无法读取。')
        if requested is not None and requested not in groups:
            raise s.Conflict('该工作群已变更或没有本项目的成员，请重新同步。')
        if room is None:
            return view(s, scan=True, selected=requested)
        entries = saved.setdefault('roles', {})
        saved['roomId'] = identity(room)
        for role, bot in matches.items():
            if bot:
                entries.setdefault(role, {}).setdefault('botId', identity(bot))
        s.write_json(profile_path(s), saved)
        return view(s, scan=True)


def update(s, data):
    role, label, choice = data.get('roleId'), data.get('name'), data.get('botId')
    if not isinstance(role, str) or role not in s.ROLES or not isinstance(label, str) or not 1 <= len(label.strip()) <= 60:
        raise ValueError('请选择岗位并填写 1–60 字的显示名称。')
    if choice is not None and not isinstance(choice, str):
        raise ValueError('请选择数字员工。')
    with s.LOCK:
        saved, room, _, candidates, matches, _ = directory(s, scan=bool(choice))
        if saved.get('unreadable'):
            raise ValueError('本机岗位配置无法读取。')
        if choice and choice not in candidates:
            raise s.Conflict('该员工已离开指定群或工作目录已变化，请重新同步。')
        entries = saved.setdefault('roles', {})
        if choice and any(other != role and identity(bot) == choice for other, bot in matches.items() if bot):
            raise s.Conflict('该数字员工已有岗位。请先解除原来的绑定。')
        entry = entries.setdefault(role, {})
        entry['name'] = label.strip()
        if 'botId' in data:
            if choice is None:
                entry.pop('botId', None)
            else:
                entry['botId'] = choice
        if room and choice:
            saved['roomId'] = identity(room)
        s.write_json(profile_path(s), saved)
        return view(s)
