"""Discover active Windows LAN addresses without contacting the internet."""
import base64
import ipaddress
import json
import os
import subprocess
from pathlib import Path


PRIVATE_NETS = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def interfaces():
    if os.name != "nt":
        raise OSError("手机网卡自动识别需要 Windows。")
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$physical = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | ForEach-Object InterfaceIndex)
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | Where-Object { $physical -contains $_.InterfaceIndex } | Select-Object IPAddress,PrefixLength,InterfaceAlias)
ConvertTo-Json -InputObject $addresses -Compress
"""
    command = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    program = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(program), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        rows = json.loads(result.stdout.decode("utf-8-sig"))
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        raise OSError("无法识别电脑网卡。请检查 Windows 网络连接，再点刷新。") from error
    found = {}
    for row in rows:
        interface = ipaddress.IPv4Interface(f"{row['IPAddress']}/{row['PrefixLength']}")
        if any(interface.ip in subnet for subnet in PRIVATE_NETS):
            found[str(interface.ip)] = (interface, row["InterfaceAlias"])
    return found
