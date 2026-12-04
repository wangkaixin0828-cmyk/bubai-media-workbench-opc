"""Start a student's local workbench using a per-user configuration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
CONFIG_TOOL = ROOT / "skills/workbench-connect/scripts/workbench_config.py"
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def identity(url):
    try:
        with LOCAL_HTTP.open(url + "/health", timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError):
        return {}


def ensure_bridge_key(config_dir):
    target = config_dir / ".state" / "bridge.key"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x", encoding="ascii") as handle:
            handle.write(secrets.token_hex(32))
    except FileExistsError:
        pass


def main():
    user_data = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "OneCompanyWorkbench"
    parser = argparse.ArgumentParser(description="启动一人公司学员工作台")
    parser.add_argument("--config", type=Path, default=user_data / "workbench.json")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    config = args.config.expanduser().resolve()
    action = "validate" if config.exists() else "init"
    subprocess.run([sys.executable, "-B", str(CONFIG_TOOL), action, "--config", str(config)], check=True)
    profile = json.loads(config.read_text(encoding="utf-8-sig"))
    if profile.get("dsh", {}).get("enabled"):
        ensure_bridge_key(config.parent)
    url = "http://127.0.0.1:" + str(profile.get("port", 18646))
    wanted = hashlib.sha256(str(config).encode("utf-8")).hexdigest()[:16]
    current = identity(url)
    if current:
        if current.get("app") != "student-workbench" or current.get("configId") != wanted:
            raise RuntimeError("端口已有其他工作台。请关闭旧窗口，或在配置中选择空闲端口。")
        if not args.no_browser:
            webbrowser.open(url)
        print("工作台正在运行。", url)
        return 0
    child = subprocess.Popen([sys.executable, "-B", str(ROOT / "core/server.py"), "--config", str(config)])
    try:
        for _ in range(100):
            if child.poll() is not None:
                raise RuntimeError("启动失败，请检查上方错误与配置文件。")
            status = identity(url)
            if status.get("app") == "student-workbench" and status.get("configId") == wanted:
                break
            time.sleep(.15)
        else:
            raise RuntimeError("工作台未在预期端口就绪，请检查端口和目录权限。")
        print("工作台已打开。手机使用期间请保持此窗口开启。", url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return child.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
