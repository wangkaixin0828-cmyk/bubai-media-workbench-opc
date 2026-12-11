"""Default editing styles, with optional overrides from the company's catalog."""
import re

STYLES = (
    ("board", "下半屏画板", "speech", "上半屏讲解，下半屏画板跟着要点换卡。"),
    ("motion", "分镜动效", "speech", "人物进入小窗，重点用矩形卡逐项讲清。"),
    ("talk", "真人口播加截图", "inserts", "保留真人口播，说到指定句子时插入截图。"),
    ("screen", "横屏录屏课", "course", "展示横屏操作，在关键步骤圈出位置。"),
    ("05-科技贴纸风", "科技贴纸风", "inserts", "用科技贴纸强调关键词，也可以插入截图。"),
    ("06-深深科技风", "深深科技风", "speech", "用科技风文字动效强调工具名、数字和关键句。"),
)


def preview_name(path):
    match = re.fullmatch(r"/editing-previews/(0[1-6]\.jpg)", path)
    return match[1] if match else None


def catalog(directory, relative):
    auto = "由剪辑专员按内容选择"
    options = [{"key": "auto", "label": auto, "name": auto, "guide": None, "image": None}]
    defaults = {}
    for number, (key, name, group, summary) in enumerate(STYLES, 1):
        defaults[number] = {"key": key, "label": f"{number} 号 · {name}", "name": name,
                            "number": number, "group": group, "summary": summary, "guide": None,
                            "preview": f"/editing-previews/{number:02d}.jpg", "image": None}
    custom = []
    for note in sorted(directory.glob("[0-9][0-9]-*.md")):
        prefix, _, name = note.stem.partition("-")
        if not name.strip() or not note.is_file() or note.resolve() != note:
            continue
        number = int(prefix)
        guide = relative / note.name
        image = note.with_suffix(".jpg")
        image_path = guide.with_suffix(".jpg").as_posix() if image.is_file() and image.resolve() == image else None
        style = defaults.get(number)
        if style and note.stem in {f"{number:02d}-{style['name']}", "03-真人口播＋截图"}:
            style.update(guide=guide.as_posix(), image=image_path)
            continue
        custom.append({"key": note.stem, "label": f"{number} 号 · {name}", "name": name, "number": number,
                       "group": "custom", "summary": "", "guide": guide.as_posix(), "image": image_path})
    return options + list(defaults.values()) + custom
