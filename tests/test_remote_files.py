import io
import posixpath

from bridge import Bridge, END, INIT_BLOCK, Profile, START


class RemoteFile(io.BytesIO):
    def __init__(self, fs, name, mode):
        self.fs, self.name, self.mode = fs, name, mode
        if 'r' in mode and name not in fs.files: raise FileNotFoundError(name)
        super().__init__(fs.files.get(name, b'') if ('r' in mode or 'a' in mode) else b'')
        if 'a' in mode: self.seek(0, 2)

    def close(self):
        if not self.closed and ('w' in self.mode or 'a' in self.mode): self.fs.files[self.name] = self.getvalue()
        super().close()


class SFTP:
    def __init__(self, initial):
        self.files = dict(initial)
        self.directories = {'/'}
        for path in initial:
            parent = posixpath.dirname(path)
            while parent and parent not in self.directories:
                self.directories.add(parent)
                parent = posixpath.dirname(parent)
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def file(self, name, mode): return RemoteFile(self, name, mode)
    def chmod(self, *_): pass
    def stat(self, name):
        if name not in self.files and name not in self.directories: raise FileNotFoundError(name)
        return object()
    def posix_rename(self, source, target): self.files[target] = self.files.pop(source)
    def remove(self, name):
        if name not in self.files: raise FileNotFoundError(name)
        del self.files[name]
    def mkdir(self, name, mode=0o700):
        assert posixpath.dirname(name) in self.directories
        self.directories.add(name)


class Client:
    def __init__(self, fs): self.fs = fs
    def open_sftp(self): return self.fs


def test_install_is_idempotent_and_keeps_original_bytes(tmp_path):
    original = '# My settings\r\nexport LANG=zh_CN.UTF-8\r\n# 保留中文\n'.encode()
    fs = SFTP({'/home/alice/.bashrc': original})
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = Client(fs)
    bridge.command = lambda *_: ''
    bridge.remote_base = '/home/alice/.config/ssh-proxy-bridge'
    bridge._install()
    bridge._install()
    result = fs.files['/home/alice/.bashrc']
    assert result.startswith(original)
    assert result.count(START.encode()) == 1
    assert result.count(END.encode()) == 1
    assert fs.files['/home/alice/.bashrc.ssh-proxy-bridge.backup'] == original


def test_uninstall_preserves_changes_added_after_install(tmp_path):
    original = b'export USER_SETTING=1\n'
    extra = b'export NEW_SETTING=2\n'
    fs = SFTP({'/home/alice/.bashrc': original + INIT_BLOCK.encode() + extra})
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = Client(fs)
    bridge.remote_base = '/home/alice/.config/ssh-proxy-bridge'
    bridge.disable = lambda **_: None
    bridge.uninstall()
    result = fs.files['/home/alice/.bashrc']
    assert original in result and extra in result
    assert START.encode() not in result
