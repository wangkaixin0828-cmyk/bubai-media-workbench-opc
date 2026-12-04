"""Dated Obsidian notes and opt-in derivatives for the 当前项目 workbench."""
import datetime as dt
import json
import re
import role_jobs
from pathlib import Path



ROOT = Path("01-Projects/每天写点什么")
LABELS = {"script": "口播稿", "topic": "选题"}



def note_path(s, date):
    if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise ValueError("请选择写作日期。")
    dt.date.fromisoformat(date)
    return s.resolve(ROOT / (date + ".md"))


def note_state(s, path):
    raw = path.read_bytes() if path.is_file() else None
    if raw is not None and len(raw) > s.MAX_FILE:
        raise ValueError("笔记过长，请在 Obsidian 中打开。")
    return {"body": raw.decode("utf-8-sig") if raw is not None else "",
            "revision": s.digest(raw) if raw is not None else "", "date": path.stem,
            "path": path.relative_to(s.VAULT).as_posix()}


def output_path(s, date, revision, kind):
    if kind == "adopted":
        return s.resolve(s.VIEWS["scripts"][0] / "01-未拍摄" / f"{date}-随写原稿-{revision[:12]}.md")
    folder = {"script": s.VIEWS["scripts"][0]/"01-未拍摄", "topic": s.VIEWS["topics"][0]}[kind]
    return s.resolve(folder / f"{date}-随写{LABELS[kind]}-{revision[:12]}.md")


def results(s, date, rev):
    if not rev:
        return {}
    items = {}
    for kind in (*LABELS, "adopted"):
        path = output_path(s,date,rev,kind)
        if path.is_file():
            if kind == "adopted" and path.relative_to(s.VAULT).as_posix() in s.removed_notes():
                continue
            text = path.read_text(encoding="utf-8-sig")
            heading = re.search(r"(?m)^# (.+)",text)
            items[kind] = {"status":"done","title":heading[1] if heading else LABELS[kind],
                           "path":path.relative_to(s.VAULT).as_posix()}
        elif kind in LABELS:
            job = role_jobs.status(s,kind,path.relative_to(s.VAULT).as_posix())
            if job:
                items[kind]=job if job["status"]!="done" else {"status":"failed","error":"已交付文件已移出原目录。"}
    return items


def read(s, date, draft_revision=None):
    with s.LOCK:
        state = note_state(s, note_path(s, date))
        rev = state["revision"] if draft_revision is None else draft_revision
        if rev and not re.fullmatch(r"[a-f0-9]{64}", rev):
            raise ValueError("草稿版本无效。")
        return state | {"resultRevision": rev, "results": results(s, date, rev)}


START = b"<!-- student-workbench:daily:start -->"
END = b"<!-- student-workbench:daily:end -->"
PERSONAL = Path("02-Areas/个人成长/每天写点什么")


def writing_body(data):
    body = data.get("body")
    if not isinstance(body, str) or not body.strip() or len(body) > 30000:
        raise ValueError("请填写 1 至 30000 字的内容。")
    body = body.replace("\r\n", "\n")
    if START.decode() in body or END.decode() in body:
        raise ValueError("正文里含工作台同步标记，请移除后再试。")
    return body


def desktop_file(s, date):
    root = s.CONFIG.personal
    folder = root / PERSONAL
    path = folder / date[:4] / (date + ".md")
    if not folder.is_dir() or path.resolve() != path or root == s.VAULT:
        raise ValueError("找不到桌面知识库原有的「每天写点什么」目录，请检查路径。")
    return path


def desktop_content(s, path, old_body, new_body):
    raw = path.read_bytes() if path.exists() else b""
    if len(raw) > s.MAX_FILE:
        raise ValueError("桌面当天笔记过大，请先在 Obsidian 核对。")
    eol = b"\r\n" if b"\r\n" in raw else b"\n"
    text = new_body.encode().replace(b"\n", eol)
    block = START + eol + text + eol + END
    if START not in raw and END not in raw:
        return raw, raw + (eol * 2 if raw else b"") + block + eol
    if raw.count(START) != 1 or raw.count(END) != 1 or raw.index(END) < raw.index(START):
        raise s.Conflict("桌面当天笔记的同步标记有变化，请在 Obsidian 核对。")
    prefix, _, rest = raw.partition(START)
    middle, _, suffix = rest.partition(END)
    normalized = middle.replace(b"\r\n", b"\n")
    if normalized not in [b"\n" + t.replace("\r\n", "\n").encode() + b"\n" for t in (old_body, new_body)]:
        raise s.Conflict("桌面知识库的同步段已被单独编辑，请先核对两份笔记。")
    return raw, prefix + block + suffix


def sync(s, data):
    if data.get("intent") not in ("manual-sync", "manual-sync-both"):
        raise ValueError("请刷新工作台后手动点击「同步到知识库」。")
    path = note_path(s, data.get("date"))
    body = writing_body(data)
    with s.LOCK:
        current = note_state(s, path)
        changed = current["body"].replace("\r\n", "\n") != body
        if changed and current["revision"] != data.get("revision"):
            raise s.Conflict("项目知识库当天笔记已有更新。请保留草稿并核对新版。")
        mirrored = False
        if s.CONFIG.personal is not None:
            mirror = desktop_file(s, path.stem)
            old, new = desktop_content(s, mirror, current["body"], body)
            if old != new:
                s.atom(mirror, new)
                mirrored = True
        try:
            if changed:
                s.atom(path, body.encode())
        except OSError as exc:
            if mirrored:
                raise ValueError("个人知识库已写入，项目知识库保存未完成。请保留草稿，再点同步补齐。") from exc
            raise
        return read(s, path.stem)


def adopt(s, data):
    date = data.get("date")
    source = note_path(s, date)
    body = writing_body(data)
    title = data.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 300 or any(ord(ch) < 32 for ch in title):
        raise ValueError("请输入 1 至 300 字的单行标题。")
    revision = s.digest(body.encode())
    path = output_path(s, date, revision, "adopted")
    with s.LOCK:
        rel = path.relative_to(s.VAULT).as_posix()
        if rel in s.removed_notes():
            raise s.Conflict("这份原稿已从文案库删除，如需使用请先恢复。")
        existed = path.exists()
        if not existed:
            current = note_state(s, source)
            stamp = s.now()
            fields = {"type": "ai-growth-script", "status": "定稿", "workbench_used_at": stamp,
                      "created": stamp[:10], "source_revision": revision, "writing_mode": "verbatim", "script_origin":"self_written"}
            if current["body"].replace("\r\n", "\n") == body:
                fields["source_note"] = current["path"]
            else:
                fields["source_draft_date"] = date
            front = "\n".join(f"{k}: {json.dumps(v,ensure_ascii=False)}" for k,v in fields.items())
            s.atom(path, f"---\n{front}\n---\n\n# {title.strip()}\n\n## 口播正文\n\n{body}".encode())
        return read(s,date,revision) | {"existing": existed}


def format_delivery(s, kind, draft, source, revision):
    title,spoken=(draft.get(k) for k in ("title","body"))
    if not all(isinstance(v,str) and v.strip() for v in (title,spoken)):
        raise ValueError("交付缺少标题或正文")
    if kind=="script":
        cover=draft.get("cover")
        if not isinstance(cover,str) or not cover.strip():
            raise ValueError("交付缺少封面文字")
        content=f"封面：{' '.join(cover.splitlines())}\n标题：{' '.join(title.splitlines())}\n\n## 口播正文\n\n{spoken}"
    else:
        content=spoken
    title=" ".join(title.splitlines())
    fields={"source_revision":revision,"created":s.now()[:10]}
    fields["source_note" if "/" in source else "source_draft_date"]=source
    if kind=="topic":
        fields.update(status="candidate", kind="topic", id="DW-"+Path(source).stem+"-"+revision[:12])
    elif kind=="script":
        fields.update(status="初稿",type="ai-growth-script",script_origin="personal_rewrite")
    front="\n".join(f"{k}: {json.dumps(v,ensure_ascii=False)}" for k,v in fields.items())
    return "---\n"+front+"\n---\n\n# "+title+"\n\n"+content+"\n"


def rewrite(s,data):
    kind=data.get("kind")
    if kind not in LABELS:
        raise ValueError("请选择口播稿或选题。")
    with s.LOCK:
        date = data.get("date")
        body = writing_body(data)
        revision = s.digest(body.encode())
        state = read(s, date, revision)
        source = state["path"] if state["body"].replace("\r\n", "\n") == body else date
        path = output_path(s, date, revision, kind)
        if not path.exists():
            key=path.relative_to(s.VAULT).as_posix()
            state["results"][kind]=role_jobs.submit(s,kind,key,
                {"label":date,"source":source,"revision":revision,"target":key},
                "平台：视频号\n写作日期："+date+"\n\n"+body)
        return state
