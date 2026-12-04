"""Per-workspace brand values, saved with the existing local configuration."""
import base64
import hashlib
import json
import struct
import zlib

DEFAULT_NAME = "一人公司工作台"
DEFAULT_SLOGAN = "记下想法，写成口播，拍完再复盘。"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def read(path):
    with path.open(encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("工作台配置格式有误。")
    return data


def logo_bytes(value):
    if not isinstance(value, str) or len(value) > 500_000:
        raise ValueError("Logo 文件过大或格式有误。")
    try:
        image = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as error:
        raise ValueError("无法读取 Logo 图片。") from error
    if (len(image) < 57 or not image.startswith(PNG_MAGIC + b"\0\0\0\rIHDR")
            or not image.endswith(b"\0\0\0\0IEND\xaeB\x60\x82")):
        raise ValueError("请选择有效的本地图片。")
    width, height = struct.unpack(">II", image[16:24])
    if not (1 <= width <= 256 and 1 <= height <= 256) or zlib.crc32(image[12:29]) != int.from_bytes(image[29:33], "big"):
        raise ValueError("Logo 图片格式或尺寸有误。")
    return image


def public(data):
    name = data.get("displayName", DEFAULT_NAME)
    slogan = data.get("brandSlogan", DEFAULT_SLOGAN)
    logo = data.get("brandLogo", "")
    signature = hashlib.sha256(json.dumps([name, slogan, logo], ensure_ascii=False).encode()).hexdigest()
    return {"displayName": name, "slogan": slogan, "revision": signature,
            "logoUrl": "/api/brand/logo?v=" + signature if logo else ""}


def line(value, limit, required):
    if not isinstance(value, str) or len(value.strip()) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"请输入最多 {limit} 个字符的单行文字。")
    if required and not value.strip():
        raise ValueError("请填写工作台名称。")
    return value.strip()


def save(path, changes, lock, write_json, conflict):
    with lock:
        data = read(path)
        if changes.get("revision") != public(data)["revision"]:
            raise conflict("品牌设置已有更新，请刷新后再修改。")
        data["displayName"] = line(changes.get("displayName"), 60, True)
        data["brandSlogan"] = line(changes.get("slogan"), 120, False)
        if "logo" in changes:
            logo = changes["logo"]
            if logo is None:
                data.pop("brandLogo", None)
            else:
                logo_bytes(logo)
                data["brandLogo"] = logo
        write_json(path, data)
        return public(data)
