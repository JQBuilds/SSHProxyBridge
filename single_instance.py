"""One desktop instance per user, with a private local activation channel."""
import hashlib
from pathlib import Path

from PySide6.QtCore import QObject, QLockFile, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class InstanceGuard(QObject):
    activated = Signal()

    def __init__(self, directory: Path, parent=None):
        super().__init__(parent)
        directory.mkdir(parents=True, exist_ok=True)
        identity = str(directory.resolve()).casefold().encode("utf-8")
        self.name = "ssh-proxy-bridge-" + hashlib.sha256(identity).hexdigest()[:24]
        self.lock = QLockFile(str(directory / "instance.lock"))
        # A long-running proxy is not stale merely because it ran for days.
        # QLockFile still detects a dead process and recovers its stale lock.
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._activate)
        self.primary = False

    def acquire_or_activate(self):
        if self.lock.tryLock(0):
            # Only the lock owner may clean up an endpoint left by a crash.
            QLocalServer.removeServer(self.name)
            if not self.server.listen(self.name):
                self.lock.unlock()
                raise RuntimeError("无法建立窗口唤醒通道：" + self.server.errorString())
            self.primary = True
            return True

        # Windows permits multiple named-pipe listeners with the same name;
        # the separate process lock prevents that from creating two apps.
        socket = QLocalSocket(self)
        socket.connectToServer(self.name)
        if not socket.waitForConnected(2000):
            raise RuntimeError("软件已在运行，暂时无法唤醒窗口。请从右下角系统托盘打开，或等待原窗口完成启动后再试。")
        socket.write(b"show\n")
        socket.waitForBytesWritten(1000)
        socket.disconnectFromServer()
        return False

    def _activate(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.disconnected.connect(socket.deleteLater)
            # Only same-user local connections can reach this endpoint.
            # No command execution or credentials are passed over the pipe.
            self.activated.emit()
            socket.disconnectFromServer()

    def close(self):
        if self.primary:
            self.server.close()
            self.lock.unlock()
            self.primary = False
