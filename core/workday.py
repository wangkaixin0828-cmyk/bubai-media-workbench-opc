"""一人公司工作台的工作记录、回执核对与日结。"""
import datetime as dt
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time


def record_file(s, *parts):
    return s.resolve(s.BRIDGE / "工作汇报" / Path(*parts))


def load(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def personal_plans(s, day):
    return record_file(s, "手动计划", day.isoformat()+".json")


def change_plan(s, data):
    today=dt.datetime.now(s.ZONE).date()
    day=dt.date.fromisoformat(data.get("date",""))
    if day not in (today,today+dt.timedelta(days=1)):
        raise ValueError("日期已变化，请刷新首页再操作。")
    key=data.get("id")
    if not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{32}",key):
        raise ValueError("请选择自己添加的计划。")
    action=data.get("action")
    path=personal_plans(s,day)
    with s.LOCK:
        rows=load(path,{})
        row=rows.get(key)
        if action=="add":
            title=data.get("title")
            if not isinstance(title,str) or not 1<=len(title.strip())<=200:
                raise ValueError("请填写 1 至 200 字的计划内容。")
            if row and (row["title"]!=title.strip() or row.get("removed")):
                raise s.Conflict("这条计划已变化，请重新打开添加窗口。")
            rows.setdefault(key,{"manualId":key,"date":day.isoformat(),"title":title.strip(),"role":"我添加的","done":False})
        elif not row:
            raise ValueError("只能操作自己添加的计划。")
        elif action=="delete":
            row["removed"]=True
        elif action=="check" and day==today and not row.get("removed") and isinstance(data.get("done"),bool):
            row["done"]=data["done"]
        else:
            raise ValueError("当前计划不能执行此操作。")
        s.write_json(path,rows)
    return {"ok":True}


def receipt_state(s, task):
    revision = task.get("receiptRevision")
    if not revision:
        return None
    return load(record_file(s, "回执处理", task["id"], revision + ".json"))


def receipt_evidence(s,t):
    evidence = []
    roots = [s.resolve(s.PROJECT), s.task_dir(t["id"])]
    for key in s.REVIEW_FOLDERS:
        folder = s.review_directory(key)
        if folder is not None:
            roots.append(folder)
    paths = re.findall(r"`([^`\r\n]+)`|<([^<>\r\n]+)>",t["receipt"])
    candidates = [Path(a or b) for a,b in paths if len(a or b)<420]
    if t.get("editing"):
        location = Path(t["deliveryFolder"])
        roots.append(location)
        if location.is_dir():
            candidates.extend(location.iterdir())
    for p in candidates:
        try:
            for base in (s.VAULT,s.task_dir(t["id"]),s.resolve(s.PROJECT/"内容资产"),s.resolve(s.PROJECT)):
                f = (base/p).resolve()
                if f.is_relative_to(s.VAULT / s.REVIEW_ROOT):
                    f = s.resolve(f.relative_to(s.VAULT))
                if not any(f.is_relative_to(root) for root in roots) or f in evidence:
                    continue
                if f.is_file() and f.stat().st_size>0:
                    evidence.append(f)
                elif f.is_dir() and f.name != "" and "工程" in f.name and any(f.iterdir()):
                    evidence.append(f)
                if f in evidence:
                    break
        except (OSError,ValueError):
            continue
    return [str(s.media_key(f, t.get("mediaDirectories", {}))) for f in evidence[:60]]


def check_receipt(s, t, *, retry_failed=False):
    files = receipt_evidence(s,t)
    ctx={"label":t["title"],"source":t["id"],"revision":t["receiptRevision"]}
    material=json.dumps({"任务":t["title"],"目标":t["objective"],"验收":t["acceptance"],
                         "回执":t["receipt"][:22000],"已查到的文件":files},ensure_ascii=False,indent=2)
    s.role_jobs.submit(s, "receipt", t["id"] + "@" + t["receiptRevision"], ctx, material, retry_failed=retry_failed)


def receipt_worker(s):
    retry = {}
    while True:
        try:
            for task in s.tasks():
                key = (task["id"],task["receiptRevision"])
                if (task["status"] != "回执已归档 · 后台核对" or task.get("roleJobKind") == "receipt"
                        or retry.get(key, 0) > time.monotonic()):
                    continue
                # A manager verification job is closed by the result importer itself.
                if (s.resolve(s.role_jobs.BASE / task.get("requestId","")) / "任务状态.json").is_file():
                    job=s.role_jobs.load(s.resolve(s.role_jobs.BASE / task["requestId"]) / "任务状态.json")
                    if job["kind"]=="receipt":
                        continue
                try:
                    check_receipt(s,task)
                    retry[key]=time.monotonic()+120
                except (OSError,ValueError,subprocess.SubprocessError):
                    retry[key] = time.monotonic()+1800
        except (OSError,ValueError):
            pass
        time.sleep(15)


def classify(s, task_id, revision, outcome, reason):
    if outcome not in {"done", "partial"} or not reason.strip():
        raise ValueError("需要写明达标或未完成的依据")
    with s.LOCK:
        task = s.load_task(task_id)
        if not task["receipt"] or task["receiptRevision"] != revision or task.get("cancelledAt"):
            raise ValueError("回执已变化或任务已取消，请重新核对")
        s.write_json(record_file(s, "回执处理", task_id, revision + ".json"),
                     {"outcome": outcome, "reason": reason, "checked": s.now()})


def keep_topic(s, data):
    path = s.relative_file(data.get("path", ""))
    rel = path.relative_to(s.VAULT).as_posix()
    if path.suffix.lower() != ".md" or not path.is_relative_to(s.resolve(s.VIEWS["topics"][0])):
        raise ValueError("请从待筛选题中选择")
    target = record_file(s, "保留选题.json")
    with s.LOCK:
        if rel in s.removed_notes():
            raise ValueError("选题已移除")
        kept = load(target, {})
        kept.setdefault(rel, s.now())
        s.write_json(target, kept)
    return {"kept": True}


def review_archive(s, notes):
    groups = {}
    root = s.VIEWS["reviews"][0]
    for note in notes:
        path = Path(note["path"])
        if not path.is_relative_to(root):
            continue
        parts = path.relative_to(root).parts
        if len(parts) < 2:
            continue
        name, file_type = note["name"], note["type"]
        document = file_type in {".md", ".html"}
        image = file_type in {".png", ".jpg", ".jpeg", ".webp"}
        if parts[0] == "作品复盘":
            is_report = re.search(r"复盘|日报|作品数据|数据台账|数据盘点", name) and not re.search(r"转写|拆解|草稿", name)
            if not is_report or not (len(parts) == 2 and document or len(parts) == 3 and parts[1] == "海报" and (document or image)):
                continue
            source, dated_name = "short", name
        elif parts[0] == "直播复盘" and len(parts) == 3 and "周复盘" not in parts[1]:
            if not (document and re.search(r"^\d\d_|复盘|数据快照|诊断|排查", name)
                    or image and re.search(r"海报|长图", name)):
                continue
            source, dated_name = "live", parts[1]
        else:
            continue
        match = re.match(r"^(20\d{2}-\d{2}-\d{2})(?:$|[ _·-])", dated_name)
        if match:
            date = match[1]
            groups.setdefault(date, {"date": date, "short": [], "live": []})[source].append(note)
    return [groups[date] for date in sorted(groups, reverse=True)]


def scheduled_agenda(s, dates, drafts_by_day, review_days):
    agenda = {date: [] for date in dates}
    if not s.CONFIG.dsh_enabled or s.BOT_STATE is None:
        return agenda
    schedule_file = s.BOT_STATE.parent.parent / "storages/schedule.json"
    scheduled = load(schedule_file, {}).get("tables", {}).get("tasks", {})
    _, bots = s.project_bots()
    owners = {
        session: role
        for role, bot in bots.items()
        if bot and bot.get("workDir") and Path(bot["workDir"]).resolve() == s.VAULT
        for session in (bot.get("sessionId"), bot.get("id"))
        if session
    }
    baseline_file = s.resolve(s.INBOX / "自媒体工作台-每日检查基线.md")
    baseline = baseline_file.read_text(encoding="utf-8-sig") if baseline_file.is_file() else ""
    for entry in scheduled.values():
        record = entry.get("record", {})
        target = entry.get("target") or {}
        owner = owners.get(target.get("sessionId"))
        if entry.get("status") != "active" or not owner:
            continue
        title = record["title"]
        recurrence = re.search(r"DTSTART;TZID=Asia/Shanghai:(\d{8})T(\d\d)(\d\d)\d\d\r?\nRRULE:FREQ=DAILY(?:\r?\n|$)",
                               record.get("rrule", ""))
        scheduled_at = record.get("scheduledAt")
        if recurrence:
            first_day, hour, minute = recurrence.groups()
            slots = [(day, f"{hour}:{minute}") for day in dates if day.replace("-", "") >= first_day]
        elif scheduled_at:
            instant = dt.datetime.fromisoformat(scheduled_at).astimezone(s.ZONE)
            slots = [(instant.date().isoformat(), instant.strftime("%H:%M"))]
        else:
            continue
        label = re.sub(r"^(?:\d{1,2}:\d{2}\s*|每天\d{1,2}点\s*)", "", title)
        for day, time_label in slots:
            if day not in agenda:
                continue
            done = owner == "复盘顾问" and "复盘" in title and day in review_days
            if owner == "内容编导" and re.search(r"晨稿|知识库更新", title):
                done = any(draft_id in baseline for draft_id in drafts_by_day.get(day, ()))
            agenda[day].append({"title": label, "role": owner, "time": time_label,
                                "detail": "已交付" if done else "已安排", "done": done})
    return agenda


def dashboard(s, notes, tasks, clock, reviews):
    today = clock.date()
    days = [(today + dt.timedelta(days=offset)).isoformat() for offset in (-1, 0, 1)]
    yesterday, current, tomorrow = days
    outputs = {d: {} for d in (yesterday, current)}

    def output(stamp, title, role, detail, section, *, path=None, review_date=None, review_type=None):
        day = (stamp or "")[:10]
        if day in outputs:
            key = (section, path or title)
            outputs[day][key] = {"title": title, "role": role, "detail": detail, "done": True, "section": section,
                                 "path": path, "reviewDate": review_date, "reviewType": review_type, "when": stamp}

    drafts_by_day = {}
    for section, name, role in (("topics", "选题已入库", "内容编导"), ("scripts", "稿件已入库", "文案库")):
        for note in notes[section]:
            path = Path(note["path"])
            if note["type"] != ".md" or not path.is_relative_to(s.VIEWS[section][0]):
                continue
            with s.relative_file(note["path"]).open("rb") as stream:
                head = stream.read(12000).decode("utf-8-sig", "replace")
            created = s.metadata_value(head, "created") or s.metadata_value(head, "created_at")
            if created[:10] not in outputs:
                continue
            if section == "scripts" and not s.script_bounds(head):
                continue
            stamp = note["updated"] if created[:10] == note["updated"][:10] else created
            output(stamp, note["title"].lstrip("｜| "), s.metadata_value(head, "owner") or role,
                   name, section, path=note["path"])
            if section == "scripts":
                draft_id = s.metadata_value(head, "content_id")
                if draft_id:
                    drafts_by_day.setdefault(created[:10], set()).add(draft_id)

    review_days = set()
    for group in reviews:
        date = group["date"]
        documents = [n for n in group["short"] if n["type"] in {".md", ".html"}]
        if documents:
            report = min(documents, key=lambda n: ("/海报/" in n["path"], "盘点" in n["name"], n["type"] != ".html"))
            review_days.add(date)
            output(report["updated"], f"作品数据复盘 · {date[5:]}", "复盘顾问", "查看复盘报告", "reviews",
                   path=report["path"], review_date=date, review_type="work")
        sessions = {}
        for note in group["live"]:
            if note["type"] in {".md", ".html"}:
                sessions.setdefault(note["where"], []).append(note)
        for files in sessions.values():
            report = next((n for n in files if re.search(r"^01_|复盘报告|节奏诊断", n["name"])), None)
            audit = next((n for n in files if re.search(r"^02_|违规排查", n["name"])), None)
            if report or audit:
                source = report or audit
                label = "直播复盘" if report else "直播违规排查"
                output(source["updated"], f"{label} · {date[5:]}", "直播运营", "查看直播归档", "reviews",
                       path=source["path"], review_date=date, review_type="live")

    filmed = {}
    for note in notes["results"]:
        path = Path(note["path"])
        in_exports = path.is_relative_to(s.EXPORTS) and len(path.relative_to(s.EXPORTS).parts) <= 2
        in_archive = path.parent.parent == s.VIEWS["results"][0]
        if note["type"] not in {".mp4", ".mov"} or not (in_exports or in_archive):
            continue
        if in_archive:
            chosen = filmed.get(path.parent)
            if chosen and note["name"] != "成片":
                continue
            filmed[path.parent] = note
        else:
            filmed[path] = note
    titles = {t["deliveryPath"]: t["editing"].get("name") or t["title"]
              for t in tasks if t.get("deliveryPath") and t.get("editing")}
    for key, note in filmed.items():
        title = titles.get(note["path"])
        if not title:
            title = Path(note["where"]).name if key != Path(note["path"]) or note["name"] == "成片" else note["name"]
            title = re.sub(r"^(?:20\d\d-\d\d-\d\d|WA-\d{8}-[0-9a-f]{8})_", "", title)
        output(max(note["updated"], note.get("receivedAt") or ""), title, "剪辑专员", "成片已入库", "results",
               path=note["path"])

    seen = set()
    for file in s.resolve(s.BRIDGE / "文案审稿").glob("*/*.json"):
        review = load(file, {})
        key = (file.parent, review.get("time"))
        if review.get("status") == "done" and key not in seen:
            seen.add(key)
            output(review.get("time"), review.get("title") or "DBS 文案审稿", "内容编导", "审稿建议已交付", "scripts")

    agenda = scheduled_agenda(s, (current, tomorrow), drafts_by_day, review_days)
    for task in tasks:
        edit = task.get("editing") or {}
        run_at = edit.get("runAt", "")
        day = run_at[:10]
        if day in agenda and edit.get("timing") == "凌晨 1 点剪辑" and not task.get("cancelledAt"):
            done = bool(task.get("deliveryPath"))
            agenda[day].append({"title": edit.get("name") or task["title"], "role": "剪辑专员", "time": run_at[11:16],
                                "detail": "已交付" if done else "已预约剪辑", "done": done})
    for day, rows in agenda.items():
        rows.sort(key=lambda row: row["time"])
        rows.extend(r for r in load(personal_plans(s, dt.date.fromisoformat(day)), {}).values() if not r.get("removed"))

    def finished(day):
        return sorted(outputs[day].values(), key=lambda row: row["when"], reverse=True)
    plan = agenda[current]
    return {"date": current, "tomorrowDate": tomorrow, "plan": plan, "today": finished(current),
            "yesterday": finished(yesterday), "pending": [row for row in plan if not row["done"]], "tomorrow": agenda[tomorrow]}


def archive(s, board, clock):
    """First snapshot after 22:00, protected against concurrent publishers."""
    import os
    import tempfile
    if clock.hour < 22:
        return
    target = record_file(s, "晚报", board["date"]+".json")
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {key:board[key] for key in ("date","today","pending","tomorrow")}
    snapshot["generated"] = clock.isoformat(timespec="seconds")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as fp:
        temp = Path(fp.name)
        json.dump(snapshot,fp,ensure_ascii=False,indent=2)
    try:
        try:
            os.link(temp,target)
        except FileExistsError:
            pass
    finally:
        temp.unlink(missing_ok=True)


def latest(s):
    folder = record_file(s,"晚报")
    path = max(folder.glob("????-??-??.json"),default=None)
    return load(path) if path else None


