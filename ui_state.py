"""Display states. Green means an observed connection, never merely configured."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Status:
    tone: str
    text: str


_TEXTS = {
    "zh_CN": {
        "ssh_ok": "SSH 已连接",
        "ssh_off": "未连接",
        "tun_ok": "已建立",
        "tun_off": "未开启",
        "reconnecting": "自动重连中",
        "waiting": "等待恢复",
        "connecting": "连接中",
        "enabling": "建立中",
        "closing": "关闭中",
        "connect_err": "连接失败",
        "enable_err": "建立失败",
        "unknown": "未检测",
        "checking": "检测中",
        "up": "端口可达",
        "down": "端口不可达",
    },
    "en_US": {
        "ssh_ok": "Connected",
        "ssh_off": "Disconnected",
        "tun_ok": "Active",
        "tun_off": "Off",
        "reconnecting": "Reconnecting",
        "waiting": "Waiting",
        "connecting": "Connecting",
        "enabling": "Starting",
        "closing": "Stopping",
        "connect_err": "Failed",
        "enable_err": "Failed",
        "unknown": "Not Checked",
        "checking": "Checking",
        "up": "Reachable",
        "down": "Unreachable",
    },
}


def connection_status(state="disconnected", activity="", local="unknown", error="", lang="zh_CN"):
    t = _TEXTS.get(lang) or _TEXTS["zh_CN"]
    server = Status("good", t["ssh_ok"]) if state != "disconnected" else Status("idle", t["ssh_off"])
    tunnel = Status("good", t["tun_ok"]) if state == "enabled" else Status("idle", t["tun_off"])
    if state == "reconnecting":
        server = Status("pending", t["reconnecting"])
        tunnel = Status("pending", t["waiting"])
    if activity == "connect":
        server = Status("pending", t["connecting"])
    if activity == "enable":
        tunnel = Status("pending", t["enabling"])
    if activity in ("disable", "disconnect"):
        tunnel = Status("pending", t["closing"])
    if error == "connect" and state == "disconnected":
        server = Status("bad", t["connect_err"])
    if error == "enable" and state != "enabled":
        tunnel = Status("bad", t["enable_err"])
    proxy = {
        "unknown": Status("idle", t["unknown"]),
        "checking": Status("pending", t["checking"]),
        "up": Status("good", t["up"]),
        "down": Status("bad", t["down"]),
    }[local]
    return server, tunnel, proxy
