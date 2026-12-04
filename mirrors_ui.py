"""Mirror manager dialog: inspect first, preview changes, then apply with backup."""
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from desktop_ui import font


PIP_PRESETS = {
    'PyPI 官方': 'https://pypi.org/simple',
    '清华 TUNA': 'https://pypi.tuna.tsinghua.edu.cn/simple',
}
CONDA_PRESETS = {
    '官方（main / r / conda-forge）': '\n'.join((
        'https://repo.anaconda.com/pkgs/main', 'https://repo.anaconda.com/pkgs/r',
        'https://conda.anaconda.org/conda-forge')),
    '清华 TUNA（main / r / conda-forge）': '\n'.join((
        'https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main',
        'https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/r',
        'https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge')),
}


class Results(QObject):
    completed = Signal(str, object, str)


class MirrorDialog(QDialog):
    def __init__(self, parent, client):
        super().__init__(parent)
        self.client = client
        self.busy, self.plan, self.snapshot = False, None, None
        self.exit_requested = False
        self.setWindowTitle('镜像源管理')
        self.resize(1000, 790)
        self.setMinimumSize(820, 620)
        self.setFont(font(11))
        if parent is not None and getattr(parent, 'active_theme', 'light') == 'dark':
            self.setStyleSheet('QDialog { background: #202320; color: #ECEEE9; } QTabWidget::pane { border: 1px solid #454D42; }')
        else:
            self.setStyleSheet('QDialog { background: #F6F7F4; } QTabWidget::pane { border: 1px solid #DDE2D7; }')
        self.results = Results(self)
        self.results.completed.connect(self.completed)
        layout = QVBoxLayout(self)
        self.summary = QLabel('连接后检查所选环境的源配置；不会安装软件或修改系统源。')
        self.summary.setWordWrap(True)
        self.summary.setMinimumHeight(46)
        layout.addWidget(self.summary)
        row = QHBoxLayout()
        row.addWidget(QLabel('Python 环境'))
        self.environment = QComboBox()
        self.environment.setEditable(True)
        self.environment.setMinimumWidth(250)
        self.environment.setToolTip('选择服务器上的 Python，或填写 ~/项目/.venv/bin/python 等可执行文件路径')
        row.addWidget(self.environment, 1)
        self.discover_button = QPushButton('发现环境')
        self.refresh_button = QPushButton('刷新配置')
        row.addWidget(self.discover_button)
        row.addWidget(self.refresh_button)
        layout.addLayout(row)
        monitor = QHBoxLayout()
        self.auto_refresh = QCheckBox('每 5 分钟刷新配置')
        monitor.addWidget(self.auto_refresh)
        note = QLabel('新建 Bash 会话的结果；已有终端、命令参数与运行中任务可能不同。')
        note.setWordWrap(True)
        monitor.addWidget(note, 1)
        layout.addLayout(monitor)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        overview = QWidget()
        box = QVBoxLayout(overview)
        self.sources = QTableWidget(0, 3)
        self.sources.setHorizontalHeaderLabels(['类别', '配置地址 / 频道', '按当前配置预计线路'])
        self.sources.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sources.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.sources.setWordWrap(True)
        self.sources.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sources.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        box.addWidget(self.sources, 1)
        self.warnings = QPlainTextEdit()
        self.warnings.setReadOnly(True)
        self.warnings.setMaximumHeight(105)
        box.addWidget(self.warnings)
        self.tabs.addTab(overview, '当前配置')
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.tabs.addTab(self.details, '配置与覆盖项')
        probe = QWidget()
        probe_box = QVBoxLayout(probe)
        probe_box.addWidget(QLabel('输入公开的索引、模型文件或其他下载地址。仅测试该地址，不使用登录令牌。'))
        self.probe_url = QLineEdit('https://pypi.tuna.tsinghua.edu.cn/simple/pip/')
        self.probe_url.setPlaceholderText('https://…')
        probe_box.addWidget(self.probe_url)
        probe_row = QHBoxLayout()
        self.probe_mode = QComboBox()
        self.probe_mode.addItems(['按当前分流', '强制直连', '强制代理'])
        probe_row.addWidget(self.probe_mode)
        self.probe_button = QPushButton('检测连接')
        self.sample_button = QPushButton('小样本测速')
        probe_row.addWidget(self.probe_button)
        probe_row.addWidget(self.sample_button)
        probe_row.addStretch()
        probe_box.addLayout(probe_row)
        tip = QLabel('连接检测最多读取 4 KB；小样本测速最多读取 256 KB。首页响应速度不等于大文件带宽。')
        tip.setWordWrap(True)
        probe_box.addWidget(tip)
        self.probe_result = QPlainTextEdit()
        self.probe_result.setReadOnly(True)
        probe_box.addWidget(self.probe_result, 1)
        self.tabs.addTab(probe, '连接检测')
        changes = QWidget()
        form = QVBoxLayout(changes)
        controls = QGridLayout()
        self.kind = QComboBox()
        self.kind.addItems(['pip', 'Conda'])
        self.scope = QComboBox()
        self.scope.addItems(['当前用户', '所选 Python 环境（pip）'])
        self.preset = QComboBox()
        controls.addWidget(QLabel('配置工具'), 0, 0)
        controls.addWidget(self.kind, 0, 1)
        controls.addWidget(QLabel('作用范围'), 0, 2)
        controls.addWidget(self.scope, 0, 3)
        controls.addWidget(QLabel('常用源'), 1, 0)
        controls.addWidget(self.preset, 1, 1, 1, 3)
        form.addLayout(controls)
        self.addresses = QPlainTextEdit()
        self.addresses.setMaximumHeight(110)
        form.addWidget(self.addresses)
        help_text = QLabel('可编辑 HTTPS 地址；Conda 每行一个频道，将替换目标文件中的 channels。\n'
                          '先预览，再应用并备份。其他设置保留；环境变量和其他层级的配置仍可能覆盖或合并。')
        help_text.setWordWrap(True)
        form.addWidget(help_text)
        actions = QHBoxLayout()
        self.preview_button = QPushButton('预览改动')
        self.apply_button = QPushButton('应用并备份')
        actions.addWidget(self.preview_button)
        actions.addWidget(self.apply_button)
        actions.addStretch()
        form.addLayout(actions)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        form.addWidget(self.diff, 1)
        backups = QHBoxLayout()
        self.backup = QComboBox()
        backups.addWidget(self.backup, 1)
        self.restore_button = QPushButton('恢复所选备份')
        backups.addWidget(self.restore_button)
        form.addLayout(backups)
        self.tabs.addTab(changes, '切换与恢复')
        self.system = QPlainTextEdit()
        self.system.setReadOnly(True)
        self.tabs.addTab(self.system, 'APT / Docker（只读）')
        footer = QHBoxLayout()
        self.status = QLabel('就绪')
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        self.close_button = QPushButton('关闭')
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self.discover_button.clicked.connect(lambda: self.start('discover'))
        self.refresh_button.clicked.connect(self.refresh)
        self.probe_button.clicked.connect(lambda: self.probe(False))
        self.sample_button.clicked.connect(lambda: self.probe(True))
        self.preview_button.clicked.connect(self.preview)
        self.apply_button.clicked.connect(lambda: self.start('apply', id=self.plan['id']))
        self.restore_button.clicked.connect(lambda: self.start('restore', id=self.backup.currentData()))
        self.close_button.clicked.connect(self.close)
        self.kind.currentIndexChanged.connect(self.change_kind)
        self.preset.currentIndexChanged.connect(self.select_preset)
        self.scope.currentIndexChanged.connect(self.invalidate)
        self.addresses.textChanged.connect(self.invalidate)
        self.environment.currentTextChanged.connect(self.invalidate)
        self.sources.cellClicked.connect(self.select_source)
        self.backup.currentIndexChanged.connect(self.buttons)
        self.timer = QTimer(self)
        self.timer.setInterval(300000)
        self.timer.timeout.connect(self.periodic_refresh)
        self.auto_refresh.toggled.connect(lambda active: self.timer.start() if active else self.timer.stop())
        parent.events.received.connect(self.bridge_event)
        self.change_kind()
        QTimer.singleShot(0, lambda: self.start('discover'))

    def buttons(self, *_):
        free = not self.busy and self.client.bridge.connected
        for widget in (self.environment, self.kind, self.scope, self.preset, self.addresses,
                       self.discover_button, self.refresh_button, self.probe_button, self.sample_button,
                       self.preview_button, self.backup, self.probe_url, self.probe_mode):
            widget.setEnabled(free)
        self.scope.setEnabled(free and self.kind.currentIndex() == 0)
        self.apply_button.setEnabled(free and bool(self.plan and self.plan.get('changed')))
        self.restore_button.setEnabled(free and bool(self.backup.currentData()))
        self.close_button.setEnabled(not self.busy)

    def invalidate(self, *_):
        self.plan = None
        self.diff.clear()
        self.buttons()

    def change_kind(self, *_):
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems(list(PIP_PRESETS if self.kind.currentIndex() == 0 else CONDA_PRESETS))
        self.preset.blockSignals(False)
        if self.kind.currentIndex() == 1:
            self.scope.setCurrentIndex(0)
        self.select_preset()

    def select_preset(self, *_):
        presets = PIP_PRESETS if self.kind.currentIndex() == 0 else CONDA_PRESETS
        self.addresses.setPlainText(presets.get(self.preset.currentText(), ''))
        self.invalidate()

    def refresh(self):
        self.start('inspect', python=self.environment.currentText().strip())

    def periodic_refresh(self):
        if not self.busy and self.isVisible() and self.client.bridge.connected:
            self.refresh()

    def preview(self):
        pip = self.kind.currentIndex() == 0
        values = dict(python=self.environment.currentText().strip(), kind='pip' if pip else 'conda',
                      scope='site' if pip and self.scope.currentIndex() else 'user')
        if pip:
            values['url'] = self.addresses.toPlainText().strip()
        else:
            values['channels'] = self.addresses.toPlainText().split()
        self.start('preview', **values)

    def probe(self, sample):
        self.start('probe', url=self.probe_url.text().strip(), sample=sample,
                   mode=('current', 'direct', 'proxy')[self.probe_mode.currentIndex()])

    def start(self, operation, **values):
        if self.busy or self.exit_requested:
            return
        if not self.client.bridge.connected:
            self.status.setText('SSH 已断开，请关闭此页面并重新连接服务器')
            return
        self.busy = True
        self.buttons()
        self.status.setText({'discover': '正在发现环境…', 'inspect': '正在读取配置…',
            'preview': '正在生成改动预览…', 'apply': '正在备份并保存…',
            'restore': '正在恢复备份…', 'probe': '正在从服务器检测连接…'}[operation])
        def worker():
            try:
                self.results.completed.emit(operation, self.client.call(operation, **values), '')
            except Exception as exc:
                self.results.completed.emit(operation, None, str(exc))
        threading.Thread(target=worker, daemon=True).start()

    def completed(self, operation, data, error):
        self.busy = False
        if self.exit_requested:
            self.close()
            return
        if error:
            self.status.setText('操作未完成：' + error)
            if operation in ('preview', 'apply'):
                self.plan = None
            self.buttons()
            return
        self.status.setText('检查完成' if operation not in ('apply', 'restore') else data['message'])
        if operation == 'discover':
            previous = self.environment.currentText()
            self.environment.clear()
            self.environment.addItems([x['python'] for x in data['environments']])
            if previous:
                self.environment.setCurrentText(previous)
            self.refresh()
        elif operation == 'inspect':
            self.render(data)
        elif operation == 'preview':
            self.plan = data
            self.diff.setPlainText(data['target'] + '\n' + data['note'] + '\n\n' +
                                   (data['diff'] if data['changed'] else '配置已经一致，无需修改。'))
        elif operation in ('apply', 'restore'):
            message = data['message']
            self.invalidate()
            self.refresh()
            self.status.setText(message + '；正在核对配置…')
        elif operation == 'probe':
            self.probe_result.setPlainText(
                '检测时间：{checked_at}\n请求地址：{url}\n开始线路：{route}\n'
                '最终地址：{final_url}\n最终预计线路：{final_route}\nHTTP 状态：{status}\n'
                '响应头耗时：{first_byte_s} 秒\n总耗时：{total_s} 秒\n'
                '读取：{bytes} 字节\n本次样本速度：{sample_kb_s} KB/s\n\n'
                'HTTP 401/403 表示服务可达但拒绝访问；样本速度不代表大文件带宽。'.format(**data))
        self.buttons()

    def render(self, data):
        self.snapshot = data
        info, pip, conda = data['info'], data['pip'], data['conda']
        self.summary.setText('Python {} · {}\n最近检查：{}'.format(info['version'], info['python'], data['checked_at']))
        rows = [('pip 主索引' if pip['installed'] else 'pip（未安装）', pip['index'], pip['route'])]
        rows += [('pip 额外索引', value, '另一个选包来源') for value in pip['extra'].split()]
        rows.extend(('Conda: ' + item['channel'], item['url'], item['route']) for item in conda.get('urls', []))
        rows.extend((m['name'] + ('' if m['installed'] else '（未安装）'), m['url'], m['route']) for m in data['models'])
        self.sources.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                self.sources.setItem(i, j, item)
        self.sources.resizeRowsToContents()
        warnings = data['warnings'] + [pip.get('error', ''), conda.get('error', '')]
        self.warnings.setPlainText('\n'.join(x for x in warnings if x))
        details = ['Python：' + info['python'], '环境目录：' + info['prefix'],
                   'pip 主索引来源：' + pip['source'], '\n发现的 pip 配置文件：', *pip['files'],
                   '\npip 有关设置：']
        details.extend(k + ' = ' + v for k, v in pip['settings'].items())
        details.append('\n本次 Bash 会话的有关环境变量（地址中的凭据已遮盖）：')
        details.extend(k + ' = ' + v for k, v in data['environment'].items())
        details.append('\nConda 配置层级：')
        for path, values in conda.get('sources', {}).items():
            details.append(path)
            details.extend('  ' + k + ': ' + str(v) for k, v in values.items())
        details.append('\n模型站点按环境变量和默认值推断，代码中的 endpoint 参数仍可覆盖。')
        self.details.setPlainText('\n'.join(details))
        system = data['system']
        lines = ['APT / Docker 仅检查，不修改配置或重启服务。', '\nAPT 配置文件：']
        for source in system['apt']:
            lines.extend([source['file'], *('  ' + url for url in source['urls'])])
        lines.append('\nDocker 磁盘配置（不保证已由服务加载）：')
        for source in system['docker']:
            lines.extend([source['file'], *('  ' + url for url in source['mirrors'])])
        lines.append('\nDocker 运行中的镜像列表：' + str(system.get('docker_running', '未获取')))
        lines.extend(system['notes'])
        self.system.setPlainText('\n'.join(lines))
        selected = self.backup.currentData()
        self.backup.clear()
        for saved in data['backups']:
            if not saved['restored']:
                name = time.strftime('%m-%d %H:%M', time.localtime(saved['created']))
                self.backup.addItem(name + ' · ' + saved['kind'] + ' · ' + saved['target'], saved['id'])
        if selected:
            index = self.backup.findData(selected)
            if index >= 0: self.backup.setCurrentIndex(index)

    def select_source(self, row, _column):
        item = self.sources.item(row, 1)
        if item and item.text().startswith(('https://', 'http://')):
            self.probe_url.setText(item.text())

    def bridge_event(self, kind, value):
        if kind == 'state' and value == 'disconnected':
            self.timer.stop()
            self.plan = None
            self.status.setText('SSH 已断开；以上为上一次检查结果，请重新连接后刷新')
            self.buttons()

    def closeEvent(self, event):
        if self.busy:
            self.status.setText('操作进行中，请完成后再关闭')
            event.ignore()
        else:
            self.timer.stop()
            super().closeEvent(event)

    def request_close_when_idle(self):
        self.exit_requested = True
        self.timer.stop()
        if not self.busy:
            self.close()

    def reject(self):
        if self.busy:
            self.status.setText('操作进行中，请完成后再关闭')
            return
        self.timer.stop()
        super().reject()
