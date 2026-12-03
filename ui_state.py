"""Display states. Green means an observed connection, never merely configured."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Status:
    tone: str
    text: str


def connection_status(state="disconnected", activity="", local="unknown", error=""):
    server = Status("good", "SSH 已连接") if state != "disconnected" else Status("idle", "未连接")
    tunnel = Status("good", "已建立") if state == "enabled" else Status("idle", "未开启")
    if state == "reconnecting":
        server = Status("pending", "自动重连中")
        tunnel = Status("pending", "等待恢复")
    if activity == "connect": server = Status("pending", "连接中")
    if activity == "enable": tunnel = Status("pending", "建立中")
    if activity in ("disable", "disconnect"): tunnel = Status("pending", "关闭中")
    if error == "connect" and state == "disconnected": server = Status("bad", "连接失败")
    if error == "enable" and state != "enabled": tunnel = Status("bad", "建立失败")
    proxy = {"unknown": Status("idle", "未检测"), "checking": Status("pending", "检测中"),
             "up": Status("good", "端口可达"), "down": Status("bad", "端口不可达")}[local]
    return server, tunnel, proxy
