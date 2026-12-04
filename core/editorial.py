"""Source badges and owner-approved writing rules for the Wang Abao vault."""
import hashlib
import re
from pathlib import Path

LABELS = {"personal_rewrite":"本人随写改写", "obsidian_article":"从 Obsidian 知识库提取的文案稿", "getnote":"得到大脑晨稿",
          "self_written":"自写文案稿", "knowledge_card":"从知识库知识卡片转过来", "live":"直播生成的短视频文案"}

def origin(text, meta):
    key = meta(text, "script_origin")
    if key in LABELS:
        return LABELS[key]
    if meta(text, "writing_mode") == "verbatim":
        return LABELS["self_written"]
    if re.search(r"(?m)^(?:source_draft_date:|source_note:.*每天写点什么)",text): return LABELS["personal_rewrite"]
    if meta(text, "source_key").startswith("GNB-"):
        return LABELS["getnote"]
    sources = re.findall(r"(?m)^[>\s*\-]*(?:来源|选题线索|原始素材)[：:]([^\n]+)", text)
    for line in sources:
        if "笔记同步助手" in line: return LABELS["obsidian_article"]
        if "得到大脑" in line: return LABELS["getnote"]
        if "直播复盘" in line or "04_短视频文案" in line: return LABELS["live"]
        if "知识卡片" in line or re.search(r"\bKC-[A-Z]+-\d+", line): return LABELS["knowledge_card"]
    if re.search(r'(?m)^source_card_ids:\s*\[[^\]\n]*KC-',text):
        return LABELS["knowledge_card"]
    return "来源待确认"

def proposals(s):
    root = s.resolve(s.PROJECT / "内容资产/04-规则库/写稿建议待确认")
    hand = s.resolve(s.PROJECT / "岗位说明书/02-内容编导.md").read_text("utf-8-sig")
    saved = {m["id"]: (m["text"].replace("\n  ", "\n"), m["scope"], m["end"])
             for m in re.finditer(r"(?m)^- (?P<text>[^\n]*(?:\n  [^\n]*)*?)（适用：(?P<scope>[^\n]*?)；有效至：(?P<end>[^\n]*?)） <!-- 建议 (?P<id>[0-9a-f]{20}) -->$", hand)}
    result = []
    for p in sorted(root.glob("*.md"),reverse=True):
        if p.resolve()!=p or p.stat().st_size>20000: continue
        doc=p.read_text("utf-8-sig")
        def field(name):
            hit=re.search(r"(?m)^"+name+r"[：:][ \t]*(.+)$",doc)
            return hit[1].strip() if hit else ""
        rule=field("建议")
        if not rule: continue
        key=hashlib.sha256(p.name.encode()).hexdigest()[:20]
        accepted_text, scope, until = saved.get(key, (rule, field("适用范围"), field("有效至")))
        result.append(dict(id=key,revision=s.digest(doc.encode()),rule=rule,source=field("依据"),
                           scope=scope,until=until,acceptedRule=accepted_text if key in saved else None,
                           accepted=f"<!-- 建议 {key} -->" in hand))
    return result

def adopt(s,data):
    with s.LOCK:
        row=next((v for v in proposals(s) if v["id"]==data.get("id")),None)
        if not row or row["revision"]!=data.get("revision"):
            raise s.Conflict("建议已更新，请刷新后核对。")
        rule = data.get("rule", row["rule"])
        scope = data.get("scope", row["scope"]) or "各来源的新写和改写"
        end = data.get("until", row["until"]) or "长期"
        if not isinstance(rule,str) or not isinstance(scope,str) or not isinstance(end,str):
            raise ValueError("请填写有效的建议、适用范围和期限。")
        rule = rule.replace("\r\n","\n").replace("\r","\n").strip()
        scope, end = scope.strip(), end.strip()
        if not 1 <= len(rule) <= 8000 or len(scope)>400 or "\n" in scope or "\r" in scope or any(
            token in rule+scope for token in ("<!--","-->","\x00")):
            raise ValueError("请填写建议正文（最多 8000 字）和一行适用范围。")
        if row["accepted"]:
            if "rule" in data and (rule,scope,end) != (row.get("acceptedRule"),row["scope"],row["until"]):
                raise s.Conflict("另一处已采纳了这条建议。请核对手册里的生效版本。")
            return {"accepted":True}
        p=s.resolve(s.PROJECT/"岗位说明书/02-内容编导.md")
        raw=p.read_bytes()
        expiry=re.fullmatch(r"(\d{4}-\d{2}-\d{2}|长期(?:有效)?)(?:\s*[（(][^（）()\r\n]{1,240}[）)])?",end)
        if not expiry: raise ValueError("有效至请填 YYYY-MM-DD 或长期，可在括号内补充说明。")
        if not expiry[1].startswith("长期"):
            try: expired=s.dt.date.fromisoformat(expiry[1])<s.dt.datetime.now(s.ZONE).date()
            except ValueError: raise ValueError("有效至请填 YYYY-MM-DD 或长期。") from None
            if expired: raise s.Conflict("这条建议已到期，请先调整适用期限。")
        heading="## 本人采纳的写稿规则"
        text=raw.decode("utf-8")
        section=re.search(r"(?m)^"+re.escape(heading)+r"[ \t]*\r?$",text)
        where=len(text)
        if section:
            following=re.search(r"(?m)^#{1,2} ",text[section.end():])
            if following: where=section.end()+following.start()
        newline="\r\n" if "\r\n" in text else "\n"
        body=rule.replace("\n","\n  ")
        addition=("" if section else "\n"+heading+"\n")+f"\n- {body}（适用：{scope}；有效至：{end}） <!-- 建议 {row['id']} -->\n"
        if p.read_bytes()!=raw: raise s.Conflict("岗位手册刚有更新，请重试。")
        s.atom(p,(text[:where]+addition.replace("\n",newline)+text[where:]).encode())
        return {"accepted":True}

