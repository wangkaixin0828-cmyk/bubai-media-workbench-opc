import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import bot_roles
import role_jobs
import threading
import uuid
import sys
import time
import workday
import editorial
import daily_writing
import branding
import media_directories
import review_edits
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from settings import command_line

APP = Path(__file__).resolve().parent
CONFIG, INIT_ONLY, DSH_HOSTED = command_line()
PROXY_KEY = os.environ.pop("BUBAI_WORKBENCH_PROXY_KEY", "") if DSH_HOSTED else ""
if DSH_HOSTED and not re.fullmatch(r"[0-9a-f]{64}", PROXY_KEY):
    sys.exit("DSH 工作台认证配置无效。")
if DSH_HOSTED:
    CONFIG = replace(CONFIG, dsh_enabled=False, dsh_state=None, dsh_app=None)
VAULT = CONFIG.vault
STATE = CONFIG.state
BOT_STATE = CONFIG.dsh_state
DSH = CONFIG.dsh_app
PROJECT = CONFIG.project
CONFIG_ID = hashlib.sha256(str(CONFIG.path).encode()).hexdigest()[:16]
INBOX = Path("00-Inbox")
BRIDGE = INBOX / "一人公司工作台"
TASKS = BRIDGE / "任务"
RULE = BRIDGE / "工作台规则.md"
PORT = CONFIG.port
ZONE = dt.timezone(dt.timedelta(hours=8))
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.RLock()
MAX_FILE = 2_000_000
HANDOFF_URL = CONFIG.dsh_url
PHONE = None
EDIT_WAKE = threading.Event()
MEDIA_SPACE = Path("媒体库")
ASSETS = MEDIA_SPACE / "素材库"
EXPORTS = MEDIA_SPACE / "成片库"
MEDIA_HOME = CONFIG.media
MEDIA_ALIASES = {ASSETS: "assets", EXPORTS: "deliveries"}
MEDIA_DEFAULTS = {kind: MEDIA_HOME / key.relative_to(MEDIA_SPACE) for key, kind in MEDIA_ALIASES.items()}
MEDIA_SETTINGS = STATE / f"media-directories-{CONFIG_ID}.json"
MEDIA_SELECTION = media_directories.load(MEDIA_SETTINGS)
LEGACY_DELIVERIES = PROJECT / "内容资产/03-成品库"
HISTORY_KEY = EXPORTS / "历史交付"
HISTORY_DIR = MEDIA_HOME / HISTORY_KEY.relative_to(MEDIA_SPACE)
REVIEW_ROOT = PROJECT / "复盘报告"
REVIEW_FOLDERS = {
    REVIEW_ROOT / "作品复盘": MEDIA_HOME / "短视频复盘",
    REVIEW_ROOT / "直播复盘": MEDIA_HOME / "直播复盘",
}
MAX_UPLOAD = 16 * 1024**3
EDIT_TEMPLATE_DIR = PROJECT / "运营规范/剪辑模板目录"
# Keep existing form values valid for pages opened before catalog-based selection.
LEGACY_TEMPLATE_KEYS = {"01-下半屏画板":"board", "02-分镜动效":"motion", "03-真人口播＋截图":"talk", "04-横屏录屏课":"screen"}
EDIT_COVER_RULE = ("从本条原视频选一帧做封面。口播比较几帧，选睁眼、清晰自然、最好带笑的一帧，避开闭眼和说话变形；"
                   "可轻微美颜和调光，按本期风格配字。竖片 3:4（1080 × 1440），横片 4:3（1440 × 1080），每个版本一张。")
EDIT_VIDEOS = {".mp4", ".mov"}
EDIT_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
EDIT_NOTES = {".md", ".txt"}
ROLES = {
    "项目经理": "01-项目负责人.md", "内容编导": "02-内容编导.md", "剪辑专员": "03-剪辑专员.md",
    "复盘顾问": "04-复盘顾问.md", "社群运营": "05-社群运营.md", "产品经理": "06-产品经理.md",
    "直播运营": "07-直播运营.md",
}
VIEWS = {
    "inbox": (INBOX, Path("02-Areas/知识卡片"), Path("03-Resources"), PROJECT / "录屏素材", PROJECT / "对标研究", ASSETS),
    "topics": (PROJECT / "内容资产/01-选题库",),
    "scripts": (PROJECT / "稿件",), "results": (LEGACY_DELIVERIES, EXPORTS),
    "reviews": (REVIEW_ROOT,),
    "rules": (PROJECT / "运营规范", PROJECT / "内容资产/04-规则库"),
}
TYPES = {".md", ".txt", ".base", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".wav", ".srt", ".docx", ".html"}
MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
         ".heic": "image/heic", ".heif": "image/heif",
         ".mp4": "video/mp4", ".mov": "video/quicktime", ".wav": "audio/wav", ".mp3": "audio/mpeg"}
TYPES.update(MEDIA)
EXTRA = {PROJECT / "00-首页.md", PROJECT / "00-今天拍什么.md", PROJECT / "交付与复盘入口.md"}
RULE_START = """# 一人公司工作台 · 可调整规则

- 先看任务卡、指定原文与岗位说明书；按实际需要查阅知识库。
- 先记录当前任务的具体约定。遇到版本冲突，在回执说明采用的依据和缺口。
- 每项任务有一个负责人。交付写回该任务目录，让下一位能找到成果。
- 标明素材出处和实际读到的范围。数据缺口可以留空，候选由本人决定是否采用。
- 业务记录保存在项目知识库。剪辑素材与交付使用本工作台配置的素材库和成片库。
- 公开发布、联系他人和收费，由本人另行决定。
"""

class Conflict(ValueError):
    pass

def now():
    return dt.datetime.now(ZONE).isoformat(timespec="seconds")

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def atom(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def write_json(path, data):
    atom(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


def media_location(kind, selections=None):
    selections = MEDIA_SELECTION if selections is None else selections
    selection = selections.get(kind)
    return Path(selection["path"]) if selection else MEDIA_DEFAULTS[kind]


def media_available(kind, selections=None):
    selections = MEDIA_SELECTION if selections is None else selections
    return media_directories.available(media_location(kind, selections), selections.get(kind))


def media_revision():
    current = {kind: {"path": str(media_location(kind)), "selection": MEDIA_SELECTION.get(kind)}
               for kind in media_directories.KINDS}
    return digest(json.dumps(current, ensure_ascii=False, sort_keys=True).encode())


def check_media_revision(revision):
    if revision is not None and revision != media_revision():
        raise Conflict("电脑上的媒体目录已变化，请刷新后重新选择文件。")


def media_folder_state():
    return {kind: {"path": str(media_location(kind)), "available": media_available(kind)}
            for kind in media_directories.KINDS}


def snapshot_media_directories():
    return {kind: MEDIA_SELECTION.get(kind) or media_directories.identify(media_location(kind))
            for kind in media_directories.KINDS if media_available(kind)}


def manage_media_folder(action, data):
    global MEDIA_SELECTION
    kind = data.get("kind")
    if kind not in media_directories.KINDS:
        raise ValueError("请选择原素材库或成片库。")
    if action == "pick":
        path = media_directories.pick_windows(media_location(kind))
        return {"path": path, "cancelled": path is None}
    if action == "open":
        with LOCK:
            check_media_revision(data.get("mediaRevision"))
            if not media_available(kind):
                raise ValueError("这个文件夹暂不可用，请连接磁盘或重新选择。")
            open_local(media_location(kind))
        return {"opened": True}
    with LOCK:
        check_media_revision(data.get("mediaRevision"))
        other = "deliveries" if kind == "assets" else "assets"
        protected = (VAULT, CONFIG.personal, STATE, APP, media_location(other),
                     *REVIEW_FOLDERS.values(), MEDIA_DEFAULTS[other])
        selected = media_directories.selection(data.get("path"), protected)
        if Path(selected["path"]).is_relative_to(HISTORY_DIR):
            raise ValueError("请选择历史交付之外的文件夹。")
        updated = {**MEDIA_SELECTION, kind: selected}
        if updated != MEDIA_SELECTION:
            write_json(MEDIA_SETTINGS, updated)
            MEDIA_SELECTION = updated
        return {"mediaFolders": media_folder_state(), "mediaRevision": media_revision()}

def review_directory(key):
    """An ordinary vault folder stays authoritative until it is moved."""
    original = VAULT / key
    external = REVIEW_FOLDERS[key]
    allowed = (external, external / "一人公司工作台") if key.name == "直播复盘" else (external,)
    if original.parent.resolve() != original.parent:
        return None
    if original.is_junction():
        destination = Path(os.readlink(original).removeprefix("\\\\?\\"))
        return destination if destination in allowed and destination.resolve() == destination and destination.is_dir() else None
    if original.is_symlink() or original.resolve() != original:
        return None
    if original.exists():
        return original if original.is_dir() else None
    for folder in reversed(allowed):
        if folder.is_dir():
            return folder if folder.resolve() == folder else None
    return original

def resolve(rel, selections=None, *, verify_media=True):
    path = Path(rel)
    if path.root or path.drive or any(part.startswith(".") or ":" in part for part in path.parts):
        raise ValueError("路径超出一人公司工作台范围")
    if path.is_relative_to(MEDIA_SPACE):
        for root, kind in MEDIA_ALIASES.items():
            if path.is_relative_to(root) and not path.is_relative_to(HISTORY_KEY):
                target = media_location(kind, selections) / path.relative_to(root)
                if verify_media:
                    current = MEDIA_SELECTION if selections is None else selections
                    if kind in current and not media_available(kind, current):
                        raise ValueError("媒体文件夹暂不可用，请连接原磁盘或重新选择。")
                    if target.resolve() != target:
                        raise ValueError("媒体路径指向外部目录")
                return target
        raise ValueError("只支持指定的素材库或成片库")
    if path.is_relative_to(REVIEW_ROOT):
        for key in REVIEW_FOLDERS:
            if path.is_relative_to(key):
                tail = path.relative_to(key)
                if tail.parts and tail.parts[0] == "历史版本":
                    raise ValueError("请选择当前归档的复盘报告")
                folder = review_directory(key)
                if folder is None:
                    raise ValueError("复盘目录没有指向约定的存放位置")
                if key.name == "直播复盘" and folder == REVIEW_FOLDERS[key] and tail.parts[:1] == ("一人公司工作台",):
                    raise ValueError("请选择当前归档的复盘报告")
                target = folder / tail
                if target.resolve() != target:
                    raise ValueError("复盘路径指向外部目录")
                return target
    target = (VAULT / path).resolve()
    if not target.is_relative_to(VAULT) or target.relative_to(VAULT) != path:
        raise ValueError("该路径指向外部目录")
    if path.is_relative_to(LEGACY_DELIVERIES) and path.suffix.lower() in EDIT_VIDEOS:
        archived = HISTORY_DIR / path.relative_to(LEGACY_DELIVERIES)
        if archived.resolve() != archived:
            raise ValueError("历史成片路径指向外部目录")
        if archived.is_file():
            return archived
    return target

def media_key(path, selections=None):
    if path.is_relative_to(HISTORY_DIR):
        return LEGACY_DELIVERIES / path.relative_to(HISTORY_DIR)
    for root, kind in MEDIA_ALIASES.items():
        base = media_location(kind, selections)
        if path.is_relative_to(base):
            return root / path.relative_to(base)
    if path.is_relative_to(MEDIA_HOME):
        for key, folder in REVIEW_FOLDERS.items():
            if path.is_relative_to(folder):
                active = review_directory(key)
                if active is not None and path.is_relative_to(active):
                    return key / path.relative_to(active)
        return MEDIA_SPACE / path.relative_to(MEDIA_HOME)
    return path.relative_to(VAULT)

def relative_file(rel, selections=None):
    path = Path(rel)
    roots = [r for group in VIEWS.values() for r in group] + [PROJECT / "岗位说明书"]
    if path not in EXTRA and not any(path.is_relative_to(r) for r in roots):
        raise ValueError("该文件未接入一人公司工作台")
    if path.is_relative_to(ASSETS) and path.suffix.lower() not in EDIT_VIDEOS | EDIT_IMAGES | EDIT_NOTES:
        raise ValueError("请选择素材库里的视频、插图或剪辑说明")
    target = resolve(path, selections)
    if not target.is_file() or target.suffix.lower() not in TYPES:
        raise ValueError("找不到可打开的文件")
    return target

def delivery_video(rel, include_removed=False):
    path = relative_file(rel)
    key = media_key(path)
    if (path.suffix.lower() not in {".mp4", ".mov"}
            or not (key.parent.parent == LEGACY_DELIVERIES or key.parent == EXPORTS or key.parent.parent == EXPORTS)):
        raise ValueError("请选择工作台内已交付的成片")
    if not include_removed and delivery_visibility_key(key) in removed_deliveries():
        raise ValueError("这条成片已删除，请先恢复")
    return path

def delivery_visibility_key(key):
    return (key.parent if key.is_relative_to(LEGACY_DELIVERIES) else key).as_posix()

def read_delivery_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def delivery_state_file(name, path):
    selection = MEDIA_SELECTION.get("deliveries")
    if Path(path).is_relative_to(EXPORTS) and selection and media_location("deliveries") != MEDIA_DEFAULTS["deliveries"]:
        scope = digest(json.dumps(selection, ensure_ascii=False, sort_keys=True).encode())[:24]
        return STATE / ("delivery-folders-" + CONFIG_ID) / scope / name
    return STATE / name


def delivery_state(name):
    default = STATE / name
    active = delivery_state_file(name, EXPORTS)
    base = read_delivery_state(default)
    if active == default:
        return base
    return {**{key: value for key, value in base.items() if not Path(key).is_relative_to(EXPORTS)},
            **read_delivery_state(active)}


def published_deliveries():
    return delivery_state("delivery-published.json")


def mark_delivery_published(data):
    with LOCK:
        check_media_revision(data.get("mediaRevision"))
        rel = media_key(delivery_video(data.get("path", ""))).as_posix()
        state_file = delivery_state_file("delivery-published.json", rel)
        published = read_delivery_state(state_file)
        if rel not in published:
            published[rel] = now()
            write_json(state_file, published)
    return {"path": rel, "publishedAt": published[rel]}

def removed_deliveries():
    return delivery_state("delivery-removed.json")

def change_delivery_visibility(data):
    action = data.get("action")
    if action not in {"delete", "restore"}:
        raise ValueError("请选择删除或恢复成片")
    with LOCK:
        check_media_revision(data.get("mediaRevision"))
        video = delivery_video(data.get("path", ""), include_removed=True)
        path = media_key(video).as_posix()
        folder = delivery_visibility_key(media_key(video))
        state_file = delivery_state_file("delivery-removed.json", folder)
        removed = read_delivery_state(state_file)
        if action == "delete":
            if path not in published_deliveries():
                raise Conflict("请先标记已发布，再删除成片")
            if folder not in removed:
                title = str(data.get("title") or video.parent.name).strip()[:200]
                removed[folder] = {"path": path, "title": title, "removedAt": now()}
        else:
            removed.pop(folder, None)
        write_json(state_file, removed)
    return {"path": path}

def notebook_uri(path):
    return "obsidian://open?path=" + quote(str(path), safe="")

def manuscript_date(text, stem):
    for key in ("created", "created_at", "date"):
        value = metadata_value(text, key)[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                return dt.date.fromisoformat(value).isoformat()
            except ValueError:
                continue
    match = re.match(r"^(?:BB-(\d{8})-|(20\d{2}-\d{2}-\d{2})(?:[-_]|$))", stem)
    if match:
        value = match[1] or match[2]
        try:
            return dt.date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return ""

def historical_video_index():
    index = HISTORY_DIR / ".历史视频索引.json"
    if index.resolve() != index:
        return {}
    try:
        data = json.loads(index.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    videos = data.get("videos") if isinstance(data, dict) else None
    return videos if isinstance(videos, dict) else {}

def item(path, history=None, rel=None):
    if rel is None:
        rel = media_key(path)
    stem = path.stem
    display_title = re.sub(r"^(?:(?:TOP|REF|BB)-\d{8}-\d{2,3}|BB-T\d+)[- _·]*", "", stem)
    if path.suffix.lower() == ".md" and any(rel.is_relative_to(root) for key in ("topics", "scripts") for root in VIEWS[key]):
        with path.open("rb") as source:
            head = source.read(8192).decode("utf-8-sig", errors="replace")
        heading = re.search(r"^# +(.+)$", head, re.MULTILINE)
        if heading:
            display_title = heading.group(1).strip()
        display_title = re.sub(r"^(?:(?:TOP|REF|BB)-\d{8}-\d{2,3}|BB-T\d+)[- _·｜|]*", "", display_title)
    stat = path.stat()
    result = {"path": rel.as_posix(), "name": stem, "title": display_title or stem,
            "where": rel.parent.as_posix(), "type": path.suffix.lower(),
            "updated": dt.datetime.fromtimestamp(stat.st_mtime, ZONE).isoformat(timespec="seconds")}
    if path.suffix.lower()==".md" and rel.is_relative_to(PROJECT / "稿件"):
        result["scriptOrigin"] = editorial.origin(head, metadata_value)
        result["scriptDate"] = manuscript_date(head, stem)
        result["scriptStatus"] = metadata_value(head, "status")
    if path.suffix.lower() in {".mp4", ".mov"} and any(rel.is_relative_to(root) for root in VIEWS["results"]):
        arrival = getattr(stat, "st_birthtime", stat.st_ctime if os.name == "nt" else stat.st_mtime)
        result["receivedAt"] = dt.datetime.fromtimestamp(arrival, ZONE).isoformat(timespec="microseconds")
        if path.is_relative_to(HISTORY_DIR):
            index = historical_video_index() if history is None else history
            entry = index.get(path.relative_to(HISTORY_DIR).as_posix())
            if isinstance(entry, dict) and entry.get("size") == stat.st_size:
                for field in ("receivedAt", "updated"):
                    value = entry.get(field)
                    try:
                        if dt.datetime.fromisoformat(value).tzinfo is not None:
                            result[field] = value
                    except (TypeError, ValueError):
                        pass
    return result


def library(view):
    found = {}
    removed = removed_notes() if view in {"topics", "scripts"} else {}
    removed_results = removed_deliveries() if view == "results" else {}
    selections = MEDIA_SELECTION
    directories = [(root, resolve(root, selections)) for root in VIEWS[view]
                   if root not in MEDIA_ALIASES or media_available(MEDIA_ALIASES[root], selections)]
    if view == "reviews":
        for key in REVIEW_FOLDERS:
            folder = review_directory(key)
            if folder is not None:
                directories.append((key, folder))
    history = {}
    if view == "results" and HISTORY_DIR.is_dir() and HISTORY_DIR.resolve() == HISTORY_DIR:
        directories.append((LEGACY_DELIVERIES, HISTORY_DIR))
        history = historical_video_index()
    for root, directory in directories:
        if not directory.is_dir():
            continue
        for folder, dirs, files in os.walk(directory, followlinks=False):
            parent = Path(folder)
            dirs[:] = [d for d in dirs if not d.startswith(".") and parent / d != VAULT / TASKS and (parent / d).resolve() == parent / d]
            if root == REVIEW_ROOT and parent == directory:
                dirs[:] = [d for d in dirs if root / d not in REVIEW_FOLDERS]
            if root in REVIEW_FOLDERS and parent == directory:
                dirs[:] = [d for d in dirs if d != "历史版本"]
                if root.name == "直播复盘" and directory == REVIEW_FOLDERS[root]:
                    dirs[:] = [d for d in dirs if d != "一人公司工作台"]
            if view == "results" and parent == directory:
                dirs[:] = [d for d in dirs if (root / d).as_posix() not in removed_results]
            if root == EXPORTS:
                dirs[:] = [d for d in dirs if d not in {"node_modules", "__pycache__", "返修资料"}]
                if parent == directory:
                    dirs[:] = [d for d in dirs if d != HISTORY_KEY.name]
                if len(parent.relative_to(directory).parts) > 1:
                    dirs.clear()
            for name in files:
                path = parent / name
                if directory == HISTORY_DIR and path.suffix.lower() not in EDIT_VIDEOS:
                    continue
                if root == ASSETS and path.suffix.lower() not in EDIT_VIDEOS | EDIT_IMAGES | EDIT_NOTES:
                    continue
                if root == EXPORTS and media_key(path, selections).as_posix() in removed_results:
                    continue
                if not name.startswith(".") and path.suffix.lower() in TYPES and path.resolve() == path and path != VAULT / RULE:
                    try:
                        key = root / path.relative_to(directory) if root in REVIEW_FOLDERS else media_key(path, selections)
                        if key.as_posix() not in removed:
                            found[key.as_posix()] = item(path, history, key)
                    except FileNotFoundError:
                        continue
    notes = sorted(found.values(), key=lambda v: (-dt.datetime.fromisoformat(v["updated"]).timestamp(), v["path"]))
    return [item(resolve(RULE)), *notes] if view == "rules" else notes

def read_note(rel):
    path = relative_file(rel)
    result = item(path)
    vault_path = VAULT / media_key(path)
    if path.is_relative_to(MEDIA_HOME) and media_key(path).is_relative_to(REVIEW_ROOT):
        result["uri"] = notebook_uri(vault_path) if vault_path.resolve() == path else None
    else:
        result["uri"] = notebook_uri(path)
    if path.suffix.lower() in MEDIA:
        result["media"] = MEDIA[path.suffix.lower()]
    if path.stat().st_size <= MAX_FILE and path.suffix.lower() in {".md", ".txt", ".srt", ".base"}:
        raw = path.read_bytes()
        result.update(text=raw.decode("utf-8-sig", errors="replace"), revision=digest(raw))
        if note_collection(path) == "scripts":
            text = result["text"]
            bounds = script_bounds(text)
            result["verbatim"] = metadata_value(text, "writing_mode") == "verbatim"
            result["scriptBody"] = text[slice(*bounds)].strip("\r\n") if bounds else None
            result["review"] = review_status(path, result["revision"])
            front = script_front(text)
            if bounds:
                result["publication"] = {kind:review_edits.field_value(text,kind,bounds,front) for kind in ("title","cover")}
            result["selected"] = bool(front and re.search(r"(?m)^workbench_used_at:", front[1]))
    return result

def note_collection(path):
    rel = media_key(path)
    if path.suffix.lower() == ".md":
        for section in ("topics", "scripts"):
            if any(rel.is_relative_to(root) for root in VIEWS[section]):
                return section
    return None

def removed_notes():
    try:
        return json.loads((STATE / "removed-notes.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}

def change_note_visibility(data):
    path = relative_file(data.get("path", ""))
    section = note_collection(path)
    action = data.get("action")
    if not section or action not in {"delete", "restore"}:
        raise ValueError("仅可删除或恢复选题和文案")
    rel = path.relative_to(VAULT).as_posix()
    with LOCK:
        removed = removed_notes()
        if action == "delete":
            note = item(path)
            removed[rel] = {"section": section, "title": note["title"], "removedAt": now()}
            if section == "scripts":
                removed[rel].update(scriptDate=note["scriptDate"], scriptStatus=note["scriptStatus"])
        elif removed.get(rel, {}).get("retiredReference"):
            raise Conflict("这篇旧稿已归档，可在 项目知识库中查看")
        else:
            removed.pop(rel, None)
        write_json(STATE / "removed-notes.json", removed)
    return {"path": rel}

def review_file(path, revision):
    key = digest(path.relative_to(VAULT).as_posix().casefold().encode())
    return resolve(BRIDGE / "文案审稿" / key / (revision + ".json"))

def review_status(path, revision):
    record = review_file(path, revision)
    with LOCK:
        prior = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else None
        if prior and prior.get("status")=="done" and "items" in prior:
            return prior
        return role_jobs.status(sys.modules[__name__],"review",str(record)) or prior

def submit_review(data):
    path = relative_file(data.get("path", ""))
    if note_collection(path) != "scripts":
        raise ValueError("请从文案库选择一篇口播稿")
    with LOCK:
        if path.stat().st_size > MAX_FILE:
            raise ValueError("稿件超出可读大小")
        raw = path.read_bytes()
        revision = digest(raw)
        if revision != data.get("revision") or path.relative_to(VAULT).as_posix() in removed_notes():
            raise Conflict("稿件已更新或删除，请刷新后再提交当前版本")
        prior = review_status(path, revision)
        if prior and (prior["status"] == "running" or (prior["status"]=="done" and "items" in prior)):
            return prior
        text = raw.decode("utf-8-sig")
        bounds = script_bounds(text)
        if not bounds or not text[slice(*bounds)].strip():
            raise ValueError("请在稿件里标明口播正文后再提交")
        return role_jobs.submit(sys.modules[__name__],"review",str(review_file(path,revision)),
            {"label":item(path)["title"],"source":path.relative_to(VAULT).as_posix(),"revision":revision}, text)

def script_front(text):
    return re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", text, re.MULTILINE | re.DOTALL)

SPOKEN_HEADING = re.compile(r"^(#{2,6})[ \t]+(?:口播正文|口播稿|正文|逐字稿|口播文案|台词)(?:\s|$|[（(：·])")
SCRIPT_DETAILS = re.compile(r"^#{2,6}\s+.*(?:拍完|下一步|拍摄|剪辑|录屏|画面|字幕|时长|字数|分镜|发布|配文|话题|封面|来源|参考|备注|审稿|交接|自查|待确认)")
SCRIPT_PREFACE = re.compile(r"^(?:#\s|>\s*来源[：:]|\*{0,2}(?:封面(?:文字)?|标题|发布标题|稿号|状态|来源)(?:[：:]|\*{2}[：:])|提示不念)")

def script_bounds(text):
    front = script_front(text)
    offset = front.end() if front else 0
    if front and metadata_value(text, "writing_mode") == "verbatim":
        marker = re.search(r"(?m)^## 口播正文\r?\n\r?\n", text[offset:])
        if marker:
            return offset + marker.end(), len(text)
    lines = text[offset:].splitlines(keepends=True)
    explicit = next((i for i, line in enumerate(lines) if SPOKEN_HEADING.match(line)), None)
    start = explicit + 1 if explicit is not None else 0
    if explicit is None:
        while start < len(lines):
            if not lines[start].strip() or SCRIPT_PREFACE.match(lines[start]):
                if re.match(r"^封面[：:]", lines[start]):
                    start += 1
                    while start < len(lines) and lines[start].strip() and not SCRIPT_PREFACE.match(lines[start]):
                        start += 1
                else:
                    start += 1
            else:
                break
    while start < len(lines) and not lines[start].strip():
        start += 1
    end = start
    while end < len(lines):
        line = lines[end]
        if SCRIPT_DETAILS.match(line) or re.match(r"^\s*>\s*\[!", line):
            break
        if explicit is None and (line.lstrip().startswith(">") or line.strip() == "---"):
            break
        end += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    if end <= start:
        return None
    return (offset + sum(map(len, lines[:start])), offset + sum(map(len, lines[:end])))

def replace_script_body(text, bounds, content, use, path):
    start, end = bounds
    newline = "\r\n" if "\r\n" in text else "\n"
    body = content.replace("\r\n", "\n").strip("\r\n").replace("\n", newline)
    if text[start:end].endswith("\n"):
        body += newline
    front = script_front(text)
    prefix = text[:start]
    if not any(SPOKEN_HEADING.match(line) for line in prefix[(front.end() if front else 0):].splitlines()):
        prefix += "## 口播正文" + newline * 2
    if use:
        stamp = f'workbench_used_at: "{now()}"'
        fields = front[1] if front else ""
        prefix = prefix[front.end():] if front else prefix
        fields = re.sub(r"(?m)^workbench_used_at:[^\r\n]*(?:\r?\n)?", "", fields)
        if path.relative_to(VAULT / VIEWS["scripts"][0]).parts[0] in {"00-待确认", "01-未拍摄", "01-待拍摄"}:
            fields = re.sub(r"(?m)^status:[^\r\n]*(?:\r?\n)?", "", fields) + "status: 定稿" + newline
            prefix = re.sub(r"(?m)^(\*\*状态[：:]\*\*[ \t]*|状态[：:][ \t]*)[^\r\n]*", r"\g<1>定稿", prefix, count=1)
        prefix = "---" + newline + fields + stamp + newline + "---" + newline + prefix
    return prefix + body + text[end:]

def save_script(data):
    path = relative_file(data.get("path", ""))
    rel = path.relative_to(VAULT).as_posix()
    if note_collection(path) != "scripts":
        raise ValueError("这里只能保存文案库的口播正文")
    title_only = "title" in data
    content = data.get("title" if title_only else "body")
    if title_only:
        if "body" in data or not isinstance(content, str) or not content.strip() or len(content)>300 or any(ord(ch)<32 for ch in content):
            raise ValueError("请输入 1 至 300 字的单行标题")
    elif not isinstance(content, str) or not content.strip() or len(content)>30000:
        raise ValueError("请输入有效的口播正文")
    with LOCK:
        if rel in removed_notes():
            raise Conflict("这份文案已删除，请先恢复")
        raw = path.read_bytes()
        if digest(raw) != data.get("revision"):
            raise Conflict("文案已在别处更新。你的改稿仍在这里，请先复制留存，再刷新核对")
        text = raw.decode("utf-8-sig")
        bounds = script_bounds(text)
        if not bounds:
            raise ValueError("这份文案的正文边界不清楚，请先在 Obsidian 标出「## 口播正文」")
        if title_only:
            updated = review_edits.replace_field(sys.modules[__name__], text, "title", content.strip())
            front = script_front(updated)
            start = front.end() if front else 0
            if not review_edits.HEADING.search(updated[start:script_bounds(updated)[0]]):
                newline = "\r\n" if "\r\n" in updated else "\n"
                updated = updated[:start] + "# " + content.strip() + newline + updated[start:]
        else:
            updated = replace_script_body(text, bounds, content, data.get("use") is True, path)
        encoded = (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + updated.encode("utf-8")
        if encoded != raw:
            backup = STATE / "文案历史" / f"{dt.datetime.now(ZONE):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}-{path.name[:72]}.bak"
            atom(backup, raw)
            if path.read_bytes() != raw:
                raise Conflict("文案刚在别处更新。请先复制留存你的改稿，再刷新核对")
            atom(path, encoded)
        return read_note(rel)

def metadata_value(text, key):
    front = script_front(text)
    if front and (field := re.search(rf"(?m)^{key}:[ \t]*([^\r\n]+)", front[1])):
        return field[1].strip().strip("\"'")
    return ""

def topic_draft(source, source_text):
    source_id = metadata_value(source_text, "id")
    source_key = metadata_value(source_text, "source_key")
    removed = removed_notes()
    for candidate in resolve(VIEWS["scripts"][0]).rglob("*.md"):
        if candidate.resolve() != candidate or candidate.stat().st_size > MAX_FILE:
            continue
        rel = candidate.relative_to(VAULT).as_posix()
        if removed.get(rel, {}).get("retiredReference"):
            continue
        candidate_text = candidate.read_text(encoding="utf-8-sig", errors="replace")
        if (metadata_value(candidate_text, "workbench_topic") == source
                or (source_id and metadata_value(candidate_text, "source_topic_id") == source_id)
                or (source_key and metadata_value(candidate_text, "source_key") == source_key)):
            return rel
    return None

PLATFORM_SKILLS = {"抖音": ("douyin-viral-script",), "小红书": ("xhs-viral-script",),
               "视频号": ("douyin-viral-script", "xhs-viral-script")}

def rewrite_topic(data):
    path = relative_file(data.get("path", ""))
    rel = path.relative_to(VAULT).as_posix()
    if note_collection(path) != "topics" or not path.is_relative_to(VAULT / VIEWS["topics"][0]):
        raise ValueError("请从选题库选择要改写的选题")
    platform = data.get("platform")
    guidance = data.get("guidance", "")
    if platform not in PLATFORM_SKILLS or not isinstance(guidance, str) or len(guidance) > 4000 or path.stat().st_size > 100_000:
        raise ValueError("改写平台或资料大小不符合要求")
    with LOCK:
        source = path.read_bytes()
        revision=digest(source)
        if revision != data.get("revision") or rel in removed_notes():
            raise Conflict("选题已更新或删除，请刷新后再试")
        source_text = source.decode("utf-8-sig")
        prior = topic_draft(rel, source_text)
        if prior:
            if prior in removed_notes():
                raise Conflict("该选题的稿件在「已删除」里，恢复后可继续编辑")
            return {"path": prior, "existing": True}
        ctx={"label":item(path)["title"],"source":rel,"revision":revision,"platform":platform}
        return role_jobs.submit(sys.modules[__name__],"rewrite",rel+"@"+revision,ctx,
            "平台："+platform+"\n补充要求："+guidance+"\n\n选题原文：\n"+source_text)

def finish_role_job(job,draft):
    ctx=job["context"]
    kind=job["kind"]
    module=sys.modules[__name__]
    if kind in daily_writing.LABELS:
        text=daily_writing.format_delivery(module,kind,draft,ctx["source"],ctx["revision"])
        target=resolve(ctx["target"])
        if not target.exists():
            atom(target,text.encode())
        return
    if kind=="receipt":
        workday.classify(module,ctx["source"],ctx["revision"],draft["outcome"],draft["reason"])
        return
    rel=ctx["source"]
    path=relative_file(rel)
    source=path.read_bytes()
    if digest(source)!=ctx["revision"] or rel in removed_notes():
        raise Conflict("原稿版本已变化或已删除，保留岗位结果，请从当前版本重新提交")
    source_text=source.decode("utf-8-sig")
    if kind=="review":
        cards=review_edits.choices(module,source_text,draft["items"])
        if not cards:
            raise ValueError("审稿建议无法对齐到当前原文")
        record=review_file(path,ctx["revision"])
        if not record.exists() or not (prior:=role_jobs.load(record)).get("items"):
            write_json(record,{"status":"done","items":cards,"time":now(),"title":ctx["label"],"sourceRevision":ctx["revision"],"taskId":job["id"]})
        return
    if kind=="rewrite":
        platform=ctx["platform"]
        if not isinstance(draft, dict):
            raise ValueError("改写结果格式有误，请重试")
        if draft.get("blocker"):
            raise ValueError(str(draft["blocker"])[:380])
        title, cover, body, notes = (str(draft.get(key, "")).strip() for key in ("title", "cover", "body", "notes"))
        title, cover = (re.sub(r"\s+", " ", value)[:100] for value in (title, cover))
        if not title or not cover or len(body) < 60 or len(body) > 5000:
            raise ValueError("改写结果缺少完整正文，未入文案库，请重试")
        with LOCK:
            if path.read_bytes() != source or rel in removed_notes():
                raise Conflict("改写期间选题已变化，请重新选用当前版本")
            if prior := topic_draft(rel, source_text):
                if prior in removed_notes():
                    raise Conflict("该选题的稿件在「已删除」里，恢复后可继续编辑")
                return {"path": prior, "existing": True}
            day = dt.datetime.now(ZONE).strftime("%Y%m%d")
            root = resolve(VIEWS["scripts"][0])
            numbers = [int(match[1]) for item in root.rglob(f"BB-{day}-*.md")
                       if (match := re.match(rf"BB-{day}-(\d+)", item.name))]
            content_id = f"BB-{day}-{max(numbers, default=0) + 1:02d}"
            clean = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", title).strip(" .") or "口播初稿"
            target = root / "01-未拍摄" / f"{content_id}-{clean}.md"
            source_id = metadata_value(source_text, "id")
            note = (f"---\ntype: ai-growth-script\ncontent_id: {content_id}\ncreated: {dt.datetime.now(ZONE).date()}\n"
                    f"status: 初稿\nsource_topic_id: {json.dumps(source_id, ensure_ascii=False)}\n"
                    f"workbench_topic: {json.dumps(rel, ensure_ascii=False)}\nplatform: {platform}\n---\n\n"
                    f"# {title}\n\n封面：{cover}\n标题：{title}\n\n## 口播正文\n\n{body}\n\n"
                    f"## 参考与交接\n\n- 对应选题：[[{Path(rel).with_suffix('').as_posix()}]]\n\n{notes}\n")
            if target.resolve() != target or target.exists():
                raise Conflict("稿件路径发生变化，请重试")
            atom(target, note.encode("utf-8"))
            return {"path": target.relative_to(VAULT).as_posix(), "existing": False}


def rule_allowed(path):
    return path == RULE or any(path.is_relative_to(root) for root in VIEWS["rules"])

def rule_config():
    try:
        return json.loads((STATE / "rules.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [RULE.as_posix()]

def save_rule(data):
    rel = data.get("path", "")
    path = relative_file(rel)
    if not rule_allowed(Path(rel)) or path.suffix.lower() != ".md":
        raise ValueError("这里仅保存 项目知识库的规则笔记")
    return save_markdown(data, path, "规则历史")

def save_handbook(data):
    rel = data.get("path", "")
    if not isinstance(rel, str) or Path(rel) not in {PROJECT / "岗位说明书" / name for name in ROLES.values()}:
        raise ValueError("请选择一人公司的岗位说明书")
    return save_markdown(data, relative_file(rel), "岗位说明历史")

def save_markdown(data, path, history_folder):
    content = data.get("text")
    if not isinstance(content, str) or not content.strip() or len(content.encode()) > MAX_FILE:
        raise ValueError("请输入有效正文")
    with LOCK:
        raw = path.read_bytes()
        if digest(raw) != data.get("revision"):
            raise Conflict("Obsidian 里的版本已更新。请先复制你刚改的内容，再重新打开核对")
        original = raw.decode("utf-8-sig")
        normalized = content.replace("\r\n", "\n")
        if normalized != original.replace("\r\n", "\n"):
            backup = STATE / history_folder / (dt.datetime.now(ZONE).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6] + "-" + path.name)
            atom(backup, raw)
            if path.read_bytes() != raw:
                raise Conflict("Obsidian 刚刚保存了新版。请先复制你刚改的内容，再重新打开核对")
            updated = normalized.replace("\n", "\r\n") if "\r\n" in original else normalized
            bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
            atom(path, bom + updated.encode("utf-8"))
        return read_note(media_key(path).as_posix())

def set_rule(data):
    rel = data.get("path", "")
    if not rule_allowed(Path(rel)) or relative_file(rel).suffix.lower() != ".md":
        raise ValueError("仅规则笔记可以加入默认参考")
    with LOCK:
        rules = rule_config()
        if data.get("enabled") is True and rel not in rules:
            rules.append(rel)
        if data.get("enabled") is False and rel in rules:
            rules.remove(rel)
        write_json(STATE / "rules.json", rules)
    return {"rules": rules}

def project_bots():
    _, room, _, _, matches, _ = bot_roles.directory(sys.modules[__name__])
    return room, matches

def bot_info():
    return bot_roles.view(sys.modules[__name__])

def task_dir(task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"WA-\d{8}-[0-9a-f]{8}", task_id):
        raise ValueError("任务编号无效")
    return resolve(TASKS / task_id)

def load_task(task_id):
    folder = task_dir(task_id)
    metadata = resolve(TASKS / task_id / "任务.json")
    raw = json.loads(metadata.read_text(encoding="utf-8"))
    receipt = folder / "回执.md"
    data = (receipt.read_bytes() if receipt.is_file() and receipt.resolve() == receipt and receipt.stat().st_size <= MAX_FILE else b"")
    result = data.decode("utf-8-sig", "replace").strip()
    rev = digest(data) if result else None
    raw["status"] = ("已验收" if result and raw.get("accepted") and raw.get("receiptRevision") == rev else
                     "收到回执 · 待验收" if result else "已交接 · 等回执" if raw.get("handedAt") else "待交接")
    raw["receipt"] = result
    raw["receiptRevision"] = rev
    raw["receiptAt"] = dt.datetime.fromtimestamp(receipt.stat().st_mtime, ZONE).isoformat(timespec="seconds") if result else None
    if raw.get("cancelledAt"):
        raw["status"] = "已取消"
    elif CONFIG.dsh_enabled and result and raw["status"] != "已验收":
        module = sys.modules[__name__]
        check = workday.receipt_state(module, raw)
        raw["status"] = ("已验收" if check and check["outcome"] == "done" else
                         "部分完成" if check else "回执已归档 · 后台核对")
        if check:
            raw["receiptSummary"] = check["reason"]
        else:
            job = role_jobs.status(module, "receipt", task_id + "@" + rev)
            if job and job["status"] == "failed":
                raw["status"] = "经理核对失败 · 待处理"
                raw["receiptSummary"] = job["message"]
    raw["uri"] = notebook_uri(folder / "任务.md")
    if edit := raw.get("editing"):
        selected = raw.get("mediaDirectories", {})
        location = (EXPORTS if edit.get("mediaLibrary") else VIEWS["results"][0]) / f"{task_id}_{edit['deliveryName']}"
        raw["editInputPaths"] = [str(resolve(path, selected, verify_media=False)) for path in raw["sources"]]
        target = resolve(location / "成片.mp4", selected, verify_media=False)
        raw["deliveryFolder"] = str(target.parent)
        active = not location.is_relative_to(EXPORTS) or media_location("deliveries", selected) == media_location("deliveries")
        available = not location.is_relative_to(EXPORTS) or media_available("deliveries", selected)
        raw["deliveryFolderAvailable"] = available and target.parent.is_dir() and target.parent.resolve() == target.parent
        if raw["deliveryFolderAvailable"] and target.resolve() == target and target.is_file() and target.stat().st_size:
            if active and (key := media_key(target, selected)) and delivery_visibility_key(key) not in removed_deliveries():
                raw["deliveryPath"] = key.as_posix()
            elif not active:
                raw["archivedDelivery"] = True
    raw["roleName"] = bot_roles.display_name(bot_roles.profile(sys.modules[__name__]), raw["role"])
    raw["instruction"] = (
        f"请由{raw['roleName']}接手一人公司工作台任务 {task_id}。\n"
        f"任务卡：{folder / '任务.md'}\n"
        f"先阅读任务卡、引用的资料以及同目录规则快照，按卡上的交付条件执行。"
        f"将真实交付和未完成项写入：{receipt}。"
        "按任务卡中的资料与交付路径读写。若需协作，请在工作群点名现有岗位，保留实际交付证据。"
    )
    if raw.get("cancelledAt"):
        raw["receiptSummary"] = "任务已取消"
    return raw

def tasks():
    root = resolve(TASKS)
    records = []
    for directory in root.iterdir():
        if not re.fullmatch(r"WA-\d{8}-[0-9a-f]{8}", directory.name) or directory.resolve() != directory:
            continue
        try:
            record = load_task(directory.name)
            if not record.get("retiredReferenceAt"):
                records.append(record)
        except (OSError, ValueError):
            continue
    return sorted(records, key=lambda record: (record["created"], record["id"]), reverse=True)

def create_task(data, editing=None, *, role_job_kind=None):
    title = str(data.get("title", "")).strip()
    objective = str(data.get("objective", "")).strip()
    acceptance = str(data.get("acceptance", "")).strip()
    role = data.get("role")
    request_id = str(data.get("requestId", ""))
    if not title or len(title) > 100 or not objective or len(objective) > 8000 or not acceptance or len(acceptance) > 3000 or not isinstance(role, str) or role not in ROLES or not re.fullmatch(r"[0-9a-f-]{36}", request_id):
        raise ValueError("请填写任务名称、负责人、目标和验收条件")
    sources = data.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 20 or any(not isinstance(rel, str) for rel in sources):
        raise ValueError("资料清单格式有误")
    with LOCK:
        if editing or any(Path(rel).is_relative_to(MEDIA_SPACE) for rel in sources):
            check_media_revision(data.get("mediaRevision"))
        template = {"title": title, "role": role, "objective": objective, "acceptance": acceptance, "sources": sources}
        if editing:
            template["editing"] = editing
        for task in tasks():
            if task.get("requestId") == request_id:
                if any(task[k] != v for k, v in template.items()):
                    raise Conflict("同一提交已登记，请新建任务")
                return task
        resolved = [relative_file(rel) for rel in dict.fromkeys(sources)]
        if editing and not media_available("deliveries"):
            raise ValueError("成片库暂不可用，请先连接磁盘或重新选择。")
        snapshots = []
        for rel in rule_config():
            rule_path = relative_file(rel)
            if not rule_allowed(Path(rel)) or rule_path.stat().st_size > MAX_FILE:
                raise ValueError("默认规则路径或文件大小无效")
            raw = rule_path.read_bytes()
            snapshots.append((rel, raw.decode("utf-8-sig"), digest(raw)))
        task_id = f"WA-{dt.datetime.now(ZONE):%Y%m%d}-{uuid.uuid4().hex[:8]}"
        folder = task_dir(task_id)
        folder.mkdir(parents=True)
        joined_sources = "\n".join(f"- {p}" for p in resolved) or "- 按任务目标查阅 项目知识库；缺失请记录。"
        record = template | {"id": task_id, "created": now(), "requestId": request_id, "rules": [{"path": rel, "revision": rev} for rel, _, rev in snapshots]}
        if editing or any(Path(rel).is_relative_to(MEDIA_SPACE) for rel in sources):
            record["mediaDirectories"] = snapshot_media_directories()
        if role_job_kind:
            record["roleJobKind"] = role_job_kind
        delivery = ""
        if editing:
            location = resolve(EXPORTS / f"{task_id}_{editing['deliveryName']}")
            delivery = ("\n## 封面与成片回传 · 固定职责\n\n"
                        f"- {EDIT_COVER_RULE} 交付文件名为 `封面图.png`。用本条主稿和画面设计，读回图片尺寸并检查头部和文字完整。\n"
                        "- 将同一张封面等比完整放入成片第 1 帧，第 2 帧进入正文。记录所选原片时码，导出后抽取第 1、2 帧核对。\n"
                        f"- 成片交付目录：{location}。顶层交 `成片.mp4` 和 `封面图.png`；字幕、原片引用、剪口、插图时点和版本留在后台的「返修资料」。"
                        "收到修改要求就沿用同单返修。不要生成或要求用户打开剪映工程。\n"
                        "- 在工作台「拍摄与剪辑 → 成品已交付」回读本条并验证预览。回执记录实际成片及封面路径、封面尺寸、抽帧结果和页面可见状态。"
                        "遇到缺项写明卡点。保留原片。\n")
        elif role in {"复盘顾问", "直播运营"}:
            section = "作品复盘" if role == "复盘顾问" else "直播复盘"
            delivery = f"\n本单如有复盘报告，归档到 {resolve(REVIEW_ROOT / section)}，回执写报告的实际路径。\n"
        atom(folder / "任务.md", (
            f"# {title}\n\n编号：{task_id}\n\n负责人：{bot_roles.display_name(bot_roles.profile(sys.modules[__name__]), role)}\n\n"
            f"按本文的岗位说明、工作台资料与指定交付目录执行。\n\n## 本次目标\n\n{objective}\n\n## 验收条件\n\n{acceptance}\n\n"
            f"## 查阅资料\n\n- {VAULT / PROJECT / '岗位说明书' / ROLES[role]}\n{joined_sources}\n\n"
            f"## 用本次规则快照接手\n\n- {folder / '规则快照.md'}\n"
            "- 若岗位说明和本次要求冲突，记录所依据的用户决定与待确认项。\n"
            f"\n## 交付回执\n\n写入 {folder / '回执.md'}，包含实际负责人、处理范围、交付物路径、核验结果与缺口或下一步。"
            "未完成时明确记阻塞。任务与回执写入 项目知识库，剪辑成片按任务卡指定目录交付。\n" + delivery
        ).encode())
        atom(folder / "规则快照.md", ("# 创建任务时的规则快照\n\n" +
             "\n\n".join(f"## {rel}\n\n{body}" for rel, body, _ in snapshots)).encode())
        write_json(folder / "任务.json", record)
        return load_task(task_id)

def change_task(data):
    task_id = data.get("id", "")
    with LOCK:
        task = load_task(task_id)
        metadata = resolve(TASKS / task_id / "任务.json")
        record = json.loads(metadata.read_text(encoding="utf-8"))
        action = data.get("action")
        if action == "handed":
            if task.get("dispatchAttempt"):
                raise Conflict("发送状态待核对，请在任务中确认是否接收。")
            record.setdefault("handedAt", now())
            record.pop("manualRetry", None)
        elif action in ("dispatch_received", "dispatch_not_received"):
            attempt = record.get("dispatchAttempt")
            if not attempt or attempt != data.get("attempt") or task["status"] != "待交接":
                raise Conflict("发送记录已更新，请重新打开任务核对。")
            record.pop("dispatchAttempt")
            if action == "dispatch_received":
                record.update(handedAt=now(), handoffSource="人工核实已接收")
                if record.get("dispatchRecipient"):
                    record["recipient"] = record["dispatchRecipient"]
                record.pop("manualRetry", None)
            else:
                record["manualRetry"] = True
            record.pop("dispatchRecipient", None)
        elif action in ("accept", "retry_receipt"):
            if not task["receipt"] or task["receiptRevision"] != data.get("revision"):
                raise Conflict("回执已变化，请重新查看后验收")
            if action == "retry_receipt":
                if task["status"] != "经理核对失败 · 待处理":
                    raise Conflict("当前回执没有待重试的核对任务。")
                workday.check_receipt(sys.modules[__name__], task, retry_failed=True)
                return load_task(task_id)
            record.update(accepted=now(), receiptRevision=task["receiptRevision"])
        else:
            raise ValueError("未知任务操作")
        write_json(metadata, record)
        return load_task(task_id)

def bridge_request(route, data=None, timeout=2):
    if not CONFIG.dsh_enabled:
        raise ValueError("数字员工尚未接入。可复制任务指令手动交接。")
    secret = CONFIG.dsh_key.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise ValueError("本机交接配置无效")
    request = Request(HANDOFF_URL + route, data=json.dumps(data).encode() if data is not None else None,
                      headers={"X-Workbench-Key": secret, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            return json.load(error)


def dispatch_task(data, *, automatic=False):
    if not CONFIG.dsh_enabled:
        raise ValueError("数字员工尚未接入。可复制任务指令手动交接。")
    task_id = data.get("id")
    with LOCK:
        task = load_task(task_id)
        if task["status"] != "待交接":
            return task
        if automatic and task.get("manualRetry"):
            return task
        if task.get("editing") and dt.datetime.fromisoformat(task["editing"]["runAt"]) > dt.datetime.now(ZONE):
            raise Conflict("已预约凌晨 1 点，到时才发送")
        selected = task.get("mediaDirectories", {})
        for path in task["sources"]:
            if task.get("editing") or Path(path).is_relative_to(MEDIA_SPACE):
                relative_file(path, selected)
        if task.get("editing", {}).get("mediaLibrary") and not media_available("deliveries", selected):
            raise ValueError("这条任务原先的成片文件夹暂不可用，请连接原磁盘后再交接。")
        if task.get("dispatchAttempt"):
            raise Conflict("上次交接尚未核对，请先查看该岗位对话，避免重复派单")
        room, matches = project_bots()
        bot = matches.get(task["role"])
        if not room or not bot:
            raise ValueError("未发送。请先在数字员工页同步工作群，并为这个岗位选择本项目成员。")
        recipient = {"botId":bot_roles.identity(bot), "groupId":bot_roles.identity(room),
                     "name":bot.get("name") or task["roleName"]}
        try:
            ready = bridge_request("/health")
        except (OSError, ValueError):
            ready = {}
        if not isinstance(ready, dict) or ready.get("app") != "student-handoff" or ready.get("recipientProtocol") != 1:
            raise ValueError("任务已保存，未派送。请核对 DS Bot 桥接是否运行，以及它是否已随工作台一并更新。")
        metadata = resolve(TASKS / task_id / "任务.json")
        record = json.loads(metadata.read_text(encoding="utf-8"))
        record["dispatchAttempt"] = uuid.uuid4().hex
        record["dispatchRecipient"] = recipient
        write_json(metadata, record)
        try:
            result = bridge_request("/dispatch", {"id": task_id, "attempt": record["dispatchAttempt"]}, timeout=45)
        except (OSError, ValueError):
            raise Conflict("发送结果待核对，请先查看对应岗位对话") from None
        if (isinstance(result, dict) and result.get("accepted") is True and result.get("role") == task["role"]
                and result.get("botId") == recipient["botId"] and result.get("groupId") == recipient["groupId"]):
            record.pop("dispatchAttempt")
            record.pop("dispatchRecipient", None)
            record.pop("editDispatchError", None)
            record.pop("editRetryAt", None)
            record.pop("manualRetry", None)
            record["handedAt"] = now()
            record["handoffSource"] = "DS Bot 已接收"
            record["recipient"] = recipient
            write_json(metadata, record)
            return load_task(task_id)
        if not isinstance(result, dict) or result.get("accepted"):
            raise Conflict("桥接未确认接收人，请先核对指定对话，再决定是否重试。")
        if not result.get("uncertain"):
            record.pop("dispatchAttempt")
            record.pop("dispatchRecipient", None)
            write_json(metadata, record)
        raise Conflict(str(result.get("error") or "DS Bot 未确认收到"))

def safe_media_name(value, fallback):
    if re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value.strip()):
        value = "_" + value
    return re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", value).strip(" .")[:80].rstrip(" .") or fallback

def matches_asset_header(ext, head):
    box = head[4:8]
    if ext in EDIT_VIDEOS:
        return box in {b"ftyp", b"wide", b"moov", b"mdat", b"free", b"skip"} and not is_heif(head)
    if ext in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
    return ext in {".heic", ".heif"} and is_heif(head)


def is_heif(head):
    brands = [head[8:12], *(head[i:i+4] for i in range(16, len(head) - 3, 4))]
    return head[4:8] == b"ftyp" and any(b in {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis"} for b in brands)


def upload_footage(stream, query, length):
    upload_id = query.get("id", [""])[0]
    original = query.get("name", [""])[0]
    ext = Path(original).suffix.lower()
    if not re.fullmatch(r"[a-f0-9]{32}", upload_id) or ext not in EDIT_VIDEOS | EDIT_IMAGES:
        raise ValueError("请选择 MP4、MOV 视频或 JPG、PNG、WebP、HEIC、HEIF 图片")
    if not 24 <= length <= MAX_UPLOAD:
        raise ValueError("素材过小或单个文件超过 16 GB")
    label = safe_media_name(query.get("label", [Path(original).stem])[0], "原片")
    key = ASSETS / (label + "-" + upload_id[:12] + ext)
    with LOCK:
        check_media_revision(query.get("mediaRevision", [None])[0])
        selection = MEDIA_SELECTION.get("assets")
        if not media_available("assets"):
            raise ValueError("原素材库暂不可用，请连接原磁盘或重新选择。")
        folder = resolve(ASSETS)
        target = resolve(key)
    if shutil.disk_usage(folder).free < length + 512 * 1024**2:
        raise ValueError("电脑磁盘空间不足，原片未保存")
    head = stream.read(24)
    if len(head) != 24 or not matches_asset_header(ext, head):
        raise ValueError("无法识别素材格式，请检查原文件和扩展名")
    tmp = folder / ("." + uuid.uuid4().hex + ".part")
    try:
        with tmp.open("xb") as output:
            output.write(head)
            remaining = length - len(head)
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("上传中断，电脑未保存此原片，请重试")
                remaining -= len(chunk)
                output.write(chunk)
        with LOCK:
            if selection != MEDIA_SELECTION.get("assets") or not media_available("assets") or target.resolve() != target:
                raise Conflict("原片保存位置已变化，请刷新后重新上传。")
            if target.exists():
                with target.open("rb") as saved, tmp.open("rb") as received:
                    if hashlib.file_digest(saved, "sha256").digest() != hashlib.file_digest(received, "sha256").digest():
                        raise Conflict("这个上传编号已有不同文件，请重新选取素材")
            else:
                tmp.rename(target)
            return item(target, rel=key)
    finally:
        tmp.unlink(missing_ok=True)

def edit_template_catalog():
    options = [{"key": "auto", "label": "由剪辑专员按内容选择", "name": "由剪辑专员按内容选择", "guide": None, "image": None}]
    directory = resolve(EDIT_TEMPLATE_DIR)
    for note in sorted(directory.glob("[0-9][0-9]-*.md")):
        number, _, name = note.stem.partition("-")
        if not name.strip() or not note.is_file() or note.resolve() != note:
            continue
        guide = EDIT_TEMPLATE_DIR / note.name
        preview = note.with_suffix(".jpg")
        label = "5号科技贴纸风" if note.stem == "05-科技贴纸风" else f"{number} {name}"
        options.append({"key": LEGACY_TEMPLATE_KEYS.get(note.stem, note.stem), "label": label, "name": label if number == "05" and name == "科技贴纸风" else name,
                        "guide": guide.as_posix(), "image": guide.with_suffix(".jpg").as_posix()
                        if preview.is_file() and preview.resolve() == preview else None})
    return options

def create_edit_task(data):
    with LOCK:
        return create_edit_task_locked(data)


def create_edit_task_locked(data):
    check_media_revision(data.get("mediaRevision"))
    assets = data.get("assets")
    inserts = data.get("broll", [])
    if not isinstance(assets, list) or not assets or not isinstance(inserts, list) or len(assets) + len(inserts) > 12:
        raise ValueError("至少选一个主视频，每单最多选 12 份视频和插图")
    if any(not isinstance(path, str) for path in assets + inserts) or set(assets) & set(inserts):
        raise ValueError("请分别指定主视频和插入素材")
    originals = [relative_file(rel) for rel in dict.fromkeys(assets)]
    if any(not file.is_relative_to(resolve(ASSETS)) or file.suffix.lower() not in EDIT_VIDEOS for file in originals):
        raise ValueError("只能选择原素材目录中的视频")
    broll = [relative_file(rel) for rel in dict.fromkeys(inserts)]
    if any(not f.is_relative_to(resolve(ASSETS)) or f.suffix.lower() not in EDIT_IMAGES | EDIT_VIDEOS for f in broll):
        raise ValueError("插入素材请选择素材库里的图片或视频")
    request_note = data.get("instructionsFile")
    note = None
    if request_note:
        note = relative_file(request_note)
        if not note.is_relative_to(resolve(ASSETS)) or note.suffix.lower() not in EDIT_NOTES or note.stat().st_size > MAX_FILE:
            raise ValueError("请选择本单素材库中的 Markdown 或文本剪辑说明")
    else:
        folders = {f.parent for f in originals}
        if len(folders) == 1 and originals[0].parent != resolve(ASSETS):
            matches = [originals[0].parent / n for n in ("剪辑说明.md", "剪辑说明.txt")]
            matches = [p for p in matches if p.is_file() and p.resolve() == p and p.stat().st_size <= MAX_FILE]
            if len(matches) == 1:
                note = matches[0]
            elif len(matches) > 1:
                raise ValueError("本片目录里有两份剪辑说明，请在表单中选用其中一份")
    script = data.get("script")
    script_note = read_note(script) if script else None
    if script_note and (note_collection(relative_file(script)) != "scripts" or script in removed_notes()):
        raise ValueError("请选择文案库中有效的稿件")
    template_key = data.get("template")
    if template_key == "05-科技贴纸风（MG15）":  # Forms opened before the template was renamed.
        template_key = "05-科技贴纸风"
    template = next((choice for choice in edit_template_catalog() if choice["key"] == template_key), None)
    mode = data.get("timing")
    label, remarks = (str(data.get(key, "")).strip() for key in ("label", "remarks"))
    request_id = data.get("requestId")
    if not template or mode not in {"now", "night", "manual"} or len(label) > 80 or len(remarks) > 2000:
        raise ValueError("请确认执行时间、剪辑模板和备注长度")
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9-]{36}", request_id):
        raise ValueError("任务编号无效，请重新打开表单")
    with LOCK:
        for task in tasks():
            if task.get("requestId") == request_id and task.get("editing"):
                return task
            edit = task.get("editing")
            same_assets = media_location("assets", task.get("mediaDirectories", {})) == media_location("assets")
            if edit and same_assets and not (task.get("cancelledAt") or task.get("receipt") or task.get("deliveryPath")) and set(assets) == set(
                edit.get("primaryAssets") or [rel for rel in task["sources"] if Path(rel).suffix.lower() in EDIT_VIDEOS]
            ):
                raise Conflict("这些原片已有剪辑任务，请到「协作任务」查看")
        clock = dt.datetime.now(ZONE).replace(microsecond=0)
        at = clock.replace(hour=1, minute=0, second=0)
        due = clock if mode != "night" else at if clock < at else at + dt.timedelta(days=1)
        name = label or (script_note["title"] if script_note else originals[0].stem)
        timing = {"now":"立即派送", "night":"凌晨 1 点派送", "manual":"待手动交接"}[mode]
        title = ("剪辑 · " + name)[:100]
        editing = {"mediaLibrary": True, "name": name, "timing": timing, "runAt": due.isoformat(), "template": template["name"],
                   "templateGuide": str(resolve(template["guide"])) if template["guide"] else None,
                   "remarks": remarks, "deliveryName": safe_media_name(name, "剪辑成片"),
                   "script": script_note["title"] if script_note else None}
        if mode == "manual":
            editing["manualOnly"] = True
        editing["primaryAssets"] = [media_key(f).as_posix() for f in originals]
        editing["broll"] = [media_key(f).as_posix() for f in broll]
        editing["instructionsFile"] = media_key(note).as_posix() if note else None
        source_paths = editing["primaryAssets"] + editing["broll"] + ([editing["instructionsFile"]] if note else [])
        facts = (f"根据用户在拍摄与剪辑页的明确授权开剪。素材名称：{name}\n"
                 f"对应文案：{editing['script'] or '未关联；结合原片和备注核对，无法确认则回报'}\n"
                 f"时间：{timing}，北京时间 {due:%Y-%m-%d %H:%M}\n剪辑模板：{template['label']}\n"
                 f"补充要求：{remarks or '无'}\n"
                 "原片已在本机，直接从任务卡路径读取。保留原音和原速，按当期用户要求及剪辑岗位现行规则执行。")
        if editing["templateGuide"]:
            facts += "\n已授权读取这份模板说明：" + editing["templateGuide"]
        facts += "\n本单主视频（依次）：\n" + "\n".join(f"- {f}" for f in originals)
        if broll:
            facts += "\n本单插入素材（按本人选择的顺序，对应备注中的编号）：\n" + "\n".join(f"{i}. {f}" for i, f in enumerate(broll, 1))
        if note:
            facts += "\n先读本单剪辑说明：" + str(note)
        facts += "\n按额外要求或剪辑说明的触发原话安排 B-roll。明确要求生成时才制作示意画面；指定截图缺失或位置不清时记在本单并询问。纯口播可直接剪。"
        task = create_task({"title": title, "role": "剪辑专员", "requestId": request_id, "objective": facts,
                            "acceptance": f"核对本条素材、插图位置与稿件。{EDIT_COVER_RULE} 检查成片首两帧、字幕和声音。"
                                          "成品库交带封面的完整视频和独立封面，后台留存返修资料，核验工作台可预览后写回回执。",
                            "sources": ([script] if script_note else []) + source_paths}, editing=editing)
    EDIT_WAKE.set()
    return task

def run_due_edit_tasks():
    while True:
        EDIT_WAKE.clear()
        next_check = dt.datetime.now(ZONE) + dt.timedelta(seconds=30)
        for task in tasks():
            if (not task.get("editing") or task["editing"].get("manualOnly") or task["status"] != "待交接"
                    or task.get("dispatchAttempt") or task.get("manualRetry")):
                continue
            eligible = max(dt.datetime.fromisoformat(task["editing"]["runAt"]),
                           dt.datetime.fromisoformat(task.get("editRetryAt") or task["created"]))
            if eligible > dt.datetime.now(ZONE):
                next_check = min(next_check, eligible)
                continue
            try:
                dispatch_task({"id": task["id"]}, automatic=True)
            except (ValueError, OSError) as error:
                with LOCK:
                    metadata = task_dir(task["id"]) / "任务.json"
                    record = json.loads(metadata.read_text(encoding="utf-8"))
                    record["editDispatchError"] = str(error)
                    record["editRetryAt"] = (dt.datetime.now(ZONE) + dt.timedelta(minutes=1)).isoformat()
                    write_json(metadata, record)
        EDIT_WAKE.wait(max(1, (next_check - dt.datetime.now(ZONE)).total_seconds()))

def retry_edit_handoff(data):
    task = load_task(data.get("id"))
    if task["role"] != "剪辑专员" or not task.get("editing"):
        raise ValueError("请选择拍摄与剪辑页面创建的剪辑任务")
    return dispatch_task({"id": task["id"]})


def capture(data):
    title = str(data.get("title", "")).strip()
    body = str(data.get("text", "")).strip()
    if not title or len(title) > 100 or not body or len(body) > 20000:
        raise ValueError("请填写素材标题和正文")
    safe = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", title).strip(" .") or "素材"
    filename = f"{dt.datetime.now(ZONE):%Y-%m-%d}-{safe[:60]}-{uuid.uuid4().hex[:5]}.md"
    target = resolve(INBOX / filename)
    atom(target, f"# {title}\n\n{body}\n".encode())
    return read_note(target.relative_to(VAULT).as_posix())


def open_local(path):
    if sys.platform != "win32":
        raise ValueError("请在系统文件管理器中打开此文件。")
    os.startfile(str(path))

class Handler(BaseHTTPRequestHandler):
    def send_data(self, data, content_type, status=200, csp=None):
        self.send_response(status)
        embedded_home = DSH_HOSTED and self.path.split("?", 1)[0] == "/" and status == 200
        frame_source = "'self'" if embedded_home else "'none'"
        for key, value in {"Content-Type": content_type, "Content-Length": str(len(data)), "Cache-Control": "no-store",
                           "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN" if embedded_home else "DENY",
                           "Content-Security-Policy": csp or f"default-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors {frame_source}; object-src 'none'"}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def send_media(self, path, download_name=None):
        content = MEDIA.get(path.suffix.lower())
        if not content:
            return self.send_json({"error": "该格式请在原应用打开"}, 415)
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            start, last = 0, size - 1
            range_header = self.headers.get("Range")
            if range_header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                if match and match[1]:
                    start = int(match[1])
                    last = min(last, int(match[2])) if match[2] else last
                elif match and match[2]:
                    start = max(0, size - int(match[2]))
                else:
                    start = size
                if start > last:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            remaining = max(0, last - start + 1)
            self.send_response(206 if range_header else 200)
            self.send_header("Content-Type", content)
            self.send_header("Content-Length", str(remaining))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if download_name is not None:
                encoded_name = quote(download_name, safe="")
                self.send_header("Content-Disposition", f"attachment; filename=\"video{path.suffix.lower()}\"; filename*=UTF-8''{encoded_name}")
            if range_header:
                self.send_header("Content-Range", f"bytes {start}-{last}/{size}")
            self.end_headers()
            stream.seek(start)
            try:
                while remaining:
                    chunk = stream.read(min(remaining, 65536))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def send_json(self, data, status=200):
        self.send_data(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def allowed(self):
        if self.headers.get("Host") not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}:
            return False
        supplied_key = self.headers.get("X-Bubai-Workbench-Proxy-Key", "")
        return not DSH_HOSTED or secrets.compare_digest(supplied_key.encode("latin-1"), PROXY_KEY.encode("ascii"))

    def do_GET(self):
        if not self.allowed():
            self.send_json({"error": "仅支持本机访问"}, 403)
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            if url.path in {"/", "/app.js", "/styles.css"}:
                file, mime = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                              "/styles.css": ("styles.css", "text/css")}[url.path]
                data = (APP / "static" / file).read_bytes()
                if DSH_HOSTED and url.path == "/":
                    data = data.replace(b'<html lang="zh-CN">', b'<html lang="zh-CN" data-workbench-host="dsh">', 1)
                self.send_data(data, mime + "; charset=utf-8")
            elif url.path == "/health":
                self.send_json({"app": "student-workbench", "vault": VAULT.name, "configId": CONFIG_ID})
            elif url.path in ("/phone", "/phone.js", "/api/mobile/status"):
                if DSH_HOSTED:
                    self.send_json({"error": "DSH 内嵌工作台不提供手机连接。"}, 404)
                elif PHONE is None:
                    self.send_json({"error": "当前安装包缺少手机连接组件。"}, 503)
                elif url.path == "/api/mobile/status":
                    self.send_json(PHONE.status())
                elif url.path == "/phone.js":
                    self.send_data(settings_js(), "text/javascript; charset=utf-8")
                else:
                    self.send_data(render_html(), "text/html; charset=utf-8", csp=(
                        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"))
            elif url.path == "/api/session":
                self.send_json({"csrf": TOKEN})
            elif url.path == "/api/brand/logo":
                self.send_data(branding.logo_bytes(branding.read(CONFIG.path).get("brandLogo", "")), "image/png")
            elif url.path == "/api/overview":
                brand = branding.public(branding.read(CONFIG.path))
                with LOCK:
                    notes = {key: library(key) for key in VIEWS}
                    records = tasks()
                    folders = media_folder_state()
                    revision = media_revision()
                    published = published_deliveries()
                    removed = removed_deliveries()
                reviews = workday.review_archive(sys.modules[__name__], notes["reviews"])
                self.send_json({"csrf": TOKEN, "vault": VAULT.name, "projectDir": PROJECT.as_posix(), "displayName": brand["displayName"], "brand": brand,
                                "personalMirror": CONFIG.personal is not None,
                                "notes": notes, "workday":build_day(notes,records,reviews),
                                "reviewArchive":reviews,
                                "bots": bot_info(), "tasks": records, "rules": rule_config(), "now": now(),
                                "editTemplates": edit_template_catalog(),
                                "publishedDeliveries": published,
                                "removedDeliveries": removed,
                                "removedNotes": removed_notes(), "writingProposals":editorial.proposals(sys.modules[__name__]),
                                "phoneFootageFolder": folders["assets"]["path"], "deliveryLibrary": folders["deliveries"]["path"],
                                "mediaFolders": folders, "mediaRevision": revision,
                                "obsidian": notebook_uri(resolve(PROJECT / "00-首页.md"))})
            elif url.path == "/api/tasks":
                records = tasks()
                # Older DS Bot bridges join these relative source paths against VAULT.
                if query.get("paths") != ["library"]:
                    for task in records:
                        if (task.get("editing") or {}).get("mediaLibrary"):
                            edit = task["editing"]
                            selected = task.get("mediaDirectories", {})
                            # Installed DS bridges predate mixed uploads and forward the remarks verbatim.
                            if edit.get("primaryAssets"):
                                task["editInputPaths"] = [str(resolve(k, selected, verify_media=False)) for k in edit["primaryAssets"]]
                            extra = [f"插入素材 {i}：{resolve(k, selected, verify_media=False)}" for i, k in enumerate(edit.get("broll", []), 1)]
                            if edit.get("instructionsFile"):
                                extra.append("本单剪辑说明：" + str(resolve(edit["instructionsFile"], selected, verify_media=False)))
                            if extra:
                                edit["remarks"] = "\n".join(filter(None, [edit.get("remarks"), *extra]))
                            for index, source in enumerate(task["sources"]):
                                if Path(source).is_relative_to(ASSETS):
                                    target = resolve(source, selected, verify_media=False)
                                    task["sources"][index] = (os.path.relpath(target, VAULT) if target.drive == VAULT.drive else str(target))
                self.send_json(records)
            elif url.path == "/api/workday":
                if query.get("view") == ["writing-proposals"]:
                    self.send_json(editorial.proposals(sys.modules[__name__]))
                elif query.get("view") == ["reviews"]:
                    self.send_json(workday.review_archive(sys.modules[__name__], library("reviews")))
                else:
                    self.send_json(build_day())
            elif url.path == "/api/writing":
                self.send_json(daily_writing.read(sys.modules[__name__],query.get("date",[now()[:10]])[0],query.get("draft",[None])[0]))
            elif url.path == "/api/media":
                requested = query.get("path", [""])[0]
                with LOCK:
                    if Path(requested).is_relative_to(MEDIA_SPACE):
                        check_media_revision(query.get("mediaRevision", [None])[0])
                    path = relative_file(requested)
                self.send_media(path)
            elif url.path == "/api/deliveries/download":
                with LOCK:
                    check_media_revision(query.get("mediaRevision", [None])[0])
                    path = delivery_video(query.get("path", [""])[0])
                title = query.get("title", [""])[0][:160]
                name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", title).strip(" .") or path.stem
                self.send_media(path, name + path.suffix.lower())
            elif url.path == "/api/note":
                rel = query.get("path", [""])[0]
                if query.get("view") == ["report"]:
                    report = relative_file(rel)
                    if report.suffix.lower() != ".html" or not media_key(report).is_relative_to(REVIEW_ROOT):
                        raise ValueError("请选择工作台里的复盘报告")
                    self.send_data(report.read_bytes(), "text/html; charset=utf-8",
                                   csp="sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                else:
                    self.send_json(read_note(rel))
            elif url.path == "/api/open-file":
                self.send_json({"error": "通过页面操作打开文件"}, 405)
            else:
                self.send_json({"error": "页面不存在"}, 404)
        except (ValueError, OSError):
            self.send_json({"error": "资料不可读取，请刷新后再试"}, 404)

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") not in {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}:
            self.send_json({"error": "当前窗口未通过工作台来源校验，请从原工作台地址重新打开。", "code": "invalid_origin"}, 403)
            return
        if self.headers.get("X-Workbench-Token") != TOKEN:
            self.send_json({"error": "工作台会话已更新，请刷新页面后再操作。", "code": "expired_session"}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            url = urlsplit(self.path)
            if url.path == "/api/editing/upload":
                if self.headers.get("Content-Type") != "application/octet-stream":
                    raise ValueError("视频上传格式不正确，请重新选取原片")
                self.connection.settimeout(120)
                self.send_json(upload_footage(self.rfile, parse_qs(url.query), length), 201)
                return
            if not 0 < length < 2 * MAX_FILE:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("请求格式有误")
            if url.path in ("/api/editing/folders/pick", "/api/editing/folders/save", "/api/editing/folders/open"):
                self.send_json(manage_media_folder(url.path.rsplit("/", 1)[-1], data))
                return
            if url.path == "/api/editing/open-task-folder":
                task = load_task(data.get("id"))
                if not task.get("deliveryFolderAvailable"):
                    raise ValueError("这条剪辑任务的成片文件夹暂不可用。")
                open_local(Path(task["deliveryFolder"]))
                self.send_json({"opened": True})
                return
            if url.path in ("/api/mobile/refresh", "/api/mobile/rotate", "/api/mobile/stop"):
                if DSH_HOSTED:
                    self.send_json({"error": "DSH 内嵌工作台不提供手机连接。"}, 404)
                elif PHONE is None:
                    self.send_json({"error": "DSH 内嵌工作台不提供手机连接。"}, 404)
                else:
                    command = {"refresh": PHONE.refresh, "rotate": PHONE.rotate, "stop": PHONE.stop}[url.path.rsplit('/', 1)[-1]]
                    self.send_json(command())
                return
            if DSH_HOSTED and url.path == "/api/bots/sync":
                self.send_json({"error": "请从协作任务复制任务指令，交给对应岗位。"}, 404)
                return
            if self.path == "/api/open-bot":
                task_id = data.get("taskId")
                target_role = load_task(task_id)["role"] if task_id is not None else None
                bot = bot_info()
                if target_role and not any(role["id"] == target_role and role["connected"] and role["inGroup"] for role in bot["roles"]):
                    raise ValueError(f"未核对到工作群的「{target_role}」岗位，请先检查 DS Bot 设置")
                if not CONFIG.dsh_enabled or not DSH or not DSH.is_file():
                    raise ValueError("此工作台尚未连接本机 DSH 桌面端。")
                open_local(DSH)
                self.send_json({"opened": True, "group": bot["group"], "role": target_role})
                return
            if self.path == "/api/open-delivery":
                check_media_revision(data.get("mediaRevision"))
                folder = delivery_video(data.get("path", "")).parent
                if data.get("kind") == "project":
                    folder = next((child for child in sorted(folder.iterdir())
                                   if "工程" in child.name and child.is_dir() and child.resolve() == child), None)
                    if folder is None:
                        raise ValueError("这条成片没有找到独立工程文件夹")
                open_local(folder)
                self.send_json({"opened": True})
                return
            if self.path == "/api/open-file":
                if Path(data.get("path", "")).is_relative_to(MEDIA_SPACE):
                    check_media_revision(data.get("mediaRevision"))
                path = relative_file(data.get("path", ""))
                open_local(path)
                self.send_json({"opened": True})
                return
            actions = {"/api/writing-rule/adopt": lambda body: editorial.adopt(sys.modules[__name__],body), "/api/handbook": save_handbook,
                       "/api/bots/sync": lambda body: bot_roles.sync(sys.modules[__name__], body),
                       "/api/bots/update": lambda body: bot_roles.update(sys.modules[__name__], body),
                       "/api/brand": lambda body: branding.save(CONFIG.path, body, LOCK, write_json, Conflict),
                       "/api/rule": save_rule, "/api/rules/enabled": set_rule, "/api/tasks": create_task,
                       "/api/tasks/update": change_task, "/api/tasks/dispatch": dispatch_task, "/api/capture": capture,
                       "/api/deliveries/published": mark_delivery_published,
                       "/api/deliveries/visibility": change_delivery_visibility, "/api/notes/visibility": change_note_visibility,
                       "/api/scripts/save": save_script, "/api/scripts/review": submit_review, "/api/topics/rewrite": rewrite_topic,
                       "/api/topics/keep": lambda body: workday.keep_topic(sys.modules[__name__],body),
                       "/api/workday/plan": lambda body: workday.change_plan(sys.modules[__name__],body),
                       "/api/writing/sync": lambda body: daily_writing.sync(sys.modules[__name__],body),
                       "/api/writing/adopt": lambda body: daily_writing.adopt(sys.modules[__name__],body),
                       "/api/writing/rewrite": lambda body: daily_writing.rewrite(sys.modules[__name__],body),
                       "/api/scripts/decision": lambda body: review_edits.apply(sys.modules[__name__],body),
                       "/api/editing/submit": create_edit_task, "/api/editing/dispatch": retry_edit_handoff}
            if self.path not in actions:
                self.send_json({"error": "页面不存在"}, 404)
                return
            self.send_json(actions[self.path](data))
        except Conflict as err:
            self.send_json({"error": str(err)}, 409)
        except (ValueError, TypeError) as err:
            self.send_json({"error": str(err)}, 400)
        except OSError:
            self.send_json({"error": "文件无法读写，请检查目录和占用情况"}, 500)

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith("5"):
            super().log_message(fmt, *args)

def create_template(path, text):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as target:
            target.write(text)
    except FileExistsError:
        pass


def initialize():
    project = resolve(PROJECT)
    empty = not project.exists() or not any(project.iterdir())
    for paths in VIEWS.values():
        for directory in paths:
            if MEDIA_ALIASES.get(directory) not in MEDIA_SELECTION:
                resolve(directory).mkdir(parents=True, exist_ok=True)
    for directory in (TASKS, daily_writing.ROOT, EDIT_TEMPLATE_DIR):
        resolve(directory).mkdir(parents=True, exist_ok=True)
    if CONFIG.personal is not None:
        personal_writing = CONFIG.personal / daily_writing.PERSONAL
        if personal_writing.resolve() != personal_writing:
            raise ValueError("个人随写目录需位于个人知识库内。")
        personal_writing.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    create_template(resolve(PROJECT / "00-首页.md"), f"# {CONFIG.name}\n\n从选题库、文案库或协作任务开始。\n")
    create_template(resolve(RULE), RULE_START)
    for role, note in ROLES.items():
        create_template(resolve(PROJECT / "岗位说明书" / note),
                        f"# {role}\n\n按任务卡读取资料、交付并记录回执。\n")
    if empty and CONFIG.demo:
        create_template(resolve(VIEWS["topics"][0] / "示例-一次选题练习.md"),
                        "# 示例｜一次选题练习\n\n找出最近学会的一件事，讲清原来的难点和一个实际例子。\n")
        create_template(resolve(VIEWS["scripts"][0] / "01-未拍摄/示例-一段口播.md"),
                        "# 示例｜一段口播\n\n## 口播正文\n\n先选一件真实做过的事，记下第一次卡在哪一步。\n")
        create_template(resolve(INBOX / "示例-灵感收集.md"), "# 示例｜一条灵感\n\n可在该目录放入自己的资料和笔记。\n")
        create_template(resolve(EDIT_TEMPLATE_DIR / "01-基础口播.md"),
                        "# 基础口播\n\n保留原声，检查字幕与画面，记录成片和修改项。\n")

def build_day(notes=None, records=None, reviews=None):
    module = sys.modules[__name__]
    clock = dt.datetime.now(ZONE)
    if notes is None:
        notes = {k:library(k) for k in ("topics","scripts","results","reviews")}
    if reviews is None:
        reviews = workday.review_archive(module, notes["reviews"])
    board = workday.dashboard(module, notes, records if records is not None else tasks(), clock, reviews)
    workday.archive(module,board,clock)
    board["night"] = workday.latest(module)
    return board

def nightly_worker():
    while True:
        try:
            clock = dt.datetime.now(ZONE)
            if clock.hour >= 22 and not workday.record_file(sys.modules[__name__],"晚报",clock.date().isoformat()+".json").exists():
                build_day()
        except (OSError,ValueError) as error:
            print("晚报暂未归档", error, file=sys.stderr, flush=True)
        time.sleep(15)

def wait_for_host(server):
    while sys.stdin.buffer.read(1):
        pass
    server.shutdown()


if __name__ == "__main__":
    initialize()
    if INIT_ONLY:
        sys.exit(0)
    if not DSH_HOSTED:
        sys.path.insert(0, str(APP.parent))
        from mobile import MobileAccess, render_html, settings_js

    with ThreadingHTTPServer(("127.0.0.1", 0 if DSH_HOSTED else PORT), Handler) as server:
        PORT = server.server_port
        if not DSH_HOSTED:
            PHONE = MobileAccess(STATE, PORT, port=CONFIG.phone_port)
        else:
            threading.Thread(target=wait_for_host, args=(server,), name="DSH 宿主连接", daemon=True).start()
        if CONFIG.dsh_enabled:
            threading.Thread(target=run_due_edit_tasks, name="剪辑任务队列", daemon=True).start()
            threading.Thread(target=role_jobs.worker, args=(sys.modules[__name__],), name="DS岗位派送", daemon=True).start()
            threading.Thread(target=workday.receipt_worker, args=(sys.modules[__name__],), name="岗位回执后台核对", daemon=True).start()
        threading.Thread(target=nightly_worker, name="工作汇报", daemon=True).start()
        print(f"BUBAI_WORKBENCH_PORT={PORT}" if DSH_HOSTED else f"{CONFIG.name} · http://127.0.0.1:{PORT}", flush=True)
        try:
            server.serve_forever()
        finally:
            if PHONE is not None:
                PHONE.close()
