"""Anchor review decisions to the same manuscript revision and field."""
import json
import re


LABELS = {"title": "发布标题|标题", "cover": "封面配文|封面文案|封面文字|封面"}
HEADING = re.compile(r"(?m)^# +(?:(?:BB-\d{8}-\d+|BB-T\d+)\s*[-｜|· ]\s*)?([^\r\n]+)")


def field_line(prefix, kind):
    return re.search(r"(?m)^[ \t]*(?:[-*>]+[ \t]*)*(?:" + LABELS[kind] +
                     r")[* \t]*[：:][* \t]*([^\r\n]*)",prefix)


def field_value(text, kind, bounds, front):
    prefix = text[front.end() if front else 0:bounds[0]]
    field = field_line(prefix,kind)
    if field and field[1].strip():
        return field[1].strip()
    if field:
        rest=re.match(r"(?:\r?\n(?![\r\n#>]|[^\r\n]{1,12}[：:])[^\r\n]+)+",prefix[field.end():])
        if rest:
            return "／".join(line.strip() for line in rest[0].splitlines() if line.strip())
    if kind == "title" and (heading := HEADING.search(prefix)):
        return heading[1].strip()
    if front and (yaml := re.search(r"(?m)^"+kind+r":[ \t]*([^\r\n]+)",front[1])):
        return yaml[1].strip().strip('"\'')
    return ""


def replace_field(s,text,kind,new):
    bounds=s.script_bounds(text)
    front=s.script_front(text)
    prefix=text[:bounds[0]]
    # Restrict field writes to the manuscript preface, beyond YAML.
    start=front.end() if front else 0
    header=prefix[start:]
    line=field_line(header,kind)
    heading=HEADING.search(header)
    newline="\r\n" if "\r\n" in text else "\n"
    if line and not line[1].strip():
        # Legacy covers may occupy several physical lines beneath an empty label.
        match=re.match(r"(?:\r?\n(?![\r\n#>]|[^\r\n]{1,12}[：:])[^\r\n]+)+",header[line.end():])
        end=line.end()+(match.end() if match else 0)
        header=header[:line.start(1)]+new+header[end:]
    elif line:
        header=header[:line.start(1)]+new+header[line.end(1):]
    if kind=="title" and (heading:=HEADING.search(header)):
        header=header[:heading.start(1)]+new+header[heading.end(1):]
    if not line and (kind=="cover" or not heading):
        heading=HEADING.search(header)
        at=heading.end() if heading else 0
        label="封面" if kind=="cover" else "标题"
        header=header[:at]+newline+label+"："+new+newline+header[at:]
    yaml=text[:start]
    if front and re.search(r"(?m)^"+kind+r":",yaml):
        yaml=re.sub(r"(?m)^"+kind+r":[^\r\n]*",lambda _:kind+": "+json.dumps(new,ensure_ascii=False),yaml,count=1)
    return yaml+header+text[bounds[0]:]


def choices(s,text,rows):
    bounds=s.script_bounds(text)
    body=text[slice(*bounds)]
    front=s.script_front(text)
    cards=[]
    for row in rows:
        kind=row["kind"]
        before=row["before"].replace("\r\n","\n").strip()
        after=row["after"].strip()
        if kind not in ("body","title","cover") or not row["reason"].strip() or not after:
            continue
        if kind=="body":
            if not before or body.replace("\r\n","\n").count(before)!=1:
                continue
        else:
            before=field_value(text,kind,bounds,front)
            after="／".join(after.splitlines()) if kind=="cover" else " ".join(after.splitlines())
        if before!=after and not any(c["kind"]==kind and c["after"]==after for c in cards):
            cards.append({"id":str(len(cards)+1),"kind":kind,"before":before,"after":after,
                          "reason":row["reason"].strip(),"decision":"pending"})
    return cards


def apply(s,data):
    path=s.relative_file(data.get("path",""))
    if s.note_collection(path)!="scripts" or data.get("decision") not in {"accept","skip"}:
        raise ValueError("请在文案库选择一条建议")
    rel=path.relative_to(s.VAULT).as_posix()
    with s.LOCK:
        raw=path.read_bytes()
        rev=s.digest(raw)
        if data.get("revision")!=rev or rel in s.removed_notes():
            raise s.Conflict("原稿已变化，请刷新后核对当前稿。")
        report=s.review_status(path,rev) or {}
        cards=report.get("items",[])
        card=next((c for c in cards if c["id"]==data.get("id")),None)
        if not card or card["decision"]!="pending":
            raise s.Conflict("这条建议已处理或不再适用，请刷新。")
        text=raw.decode("utf-8-sig")
        updated=text
        if data["decision"]=="skip":
            card["decision"]="skipped"
        else:
            bounds=s.script_bounds(text)
            kind=card["kind"]
            if not bounds:
                raise s.Conflict("原稿正文已变化")
            if kind=="body":
                body=text[slice(*bounds)]
                newline="\r\n" if "\r\n" in text else "\n"
                old=card["before"].replace("\n",newline)
                if body.count(old)!=1:
                    raise s.Conflict("在当前正文中无法唯一定位原句，请重新审稿。")
                updated=text[:bounds[0]]+body.replace(old,card["after"].replace("\r\n","\n").replace("\n",newline),1)+text[bounds[1]:]
            else:
                if field_value(text,kind,bounds,s.script_front(text))!=card["before"]:
                    raise s.Conflict("标题或封面已变化，请刷新。")
                updated=replace_field(s,text,kind,card["after"])
            card["decision"]="accepted"
            new_body=updated[slice(*s.script_bounds(updated))].replace("\r\n","\n")
            for other in cards:
                if other["decision"]=="pending" and ((kind!="body" and other["kind"]==kind) or
                        (other["kind"]=="body" and new_body.count(other["before"])!=1)):
                    other["decision"]="superseded"
        encoded=(b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"")+updated.encode("utf8")
        current=s.review_file(path,s.digest(encoded))
        if path.read_bytes()!=raw:
            raise s.Conflict("原稿刚有更新，请刷新。")
        if raw!=encoded:
            s.atom(s.APP/"文案历史"/(rev+"-"+path.name[:64]+".bak"),raw)
        s.write_json(current,report)
        if raw!=encoded:
            s.atom(path,encoded)
        return s.read_note(rel)
