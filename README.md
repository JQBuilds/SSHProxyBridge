# SSH Proxy Bridge · 远程代理开关

跨平台（Windows & macOS）桌面工具，让 Linux 服务器通过 SSH 反向隧道使用本机的 HTTP / Mixed 代理。
可以配合 VS Code、Cursor、Antigravity、Codex、终端或其他远程工具使用。它会建立自己的 SSH 连接。

界面采用浅色 / 深色 / 跟随系统三模式圆角毛玻璃布局（Windows 11 支持明暗 DWM Acrylic，macOS 支持原生字体回退），内置中英双语实时切换、设置中心、开机自启与顶部实时转发速率波形监控。原有服务器配置继续保留。

- **macOS 安装与打包说明**：详见 [docs/INSTALL_MACOS.md](docs/INSTALL_MACOS.md)（支持 Apple Silicon `arm64` 与 Intel `x64` `.dmg` 安装包，GitHub Actions 在发版时自动构建并上传至 GitHub Releases）。

应用采用「回链」Logo：交叠的隧道与向左回折的箭头表达 SSH 反向连接。窗口标题栏使用透明标志，程序、任务栏和托盘使用浅色圆角底，兼顾深浅色系统背景。Windows 图标包含 16–256 像素的九档尺寸，适配不同缩放比例。源图与设计提示词位于 `assets/branding/`，运行 `tools/Build-Logo.ps1` 可重新生成应用图标。

顶部状态灯独立显示：

- **远程服务器**：本工具建立的 SSH 会话。
- **反向隧道**：服务器回环端口的反向转发。
- **本机代理**：每 7 秒检测一次本机 TCP 端口，显示“端口可达”不代表外网出口已通过验证；完整链路请点“测试外网”。

绿色为已连接，黄色为处理中，红色为失败，灰色为未连接或未检测。说明文字集中在右上角“使用说明”和控件悬浮提示中。选中左侧服务器后，点击“删除服务器”并确认即可删除本地配置；已连接时请先断开 SSH。删除不会修改远程服务器文件。“连接动态”右侧的更多菜单也保留删除入口，并提供移除服务器自动配置和清空日志。

导入 SSH config 时，按服务器地址（忽略大小写）、SSH 端口和用户名检查重复项，包括同一次导入中的多个别名。已存在的服务器会跳过，保留原有名称、登录及代理设置；完成后显示新增和跳过数量。历史重复项可选中后逐个删除。

Windows 任务栏图标支持标准最小化/恢复行为：窗口处于前台时点击图标最小化，最小化后点击恢复。右上角的最小化按钮同样可用，最小化期间 SSH 与代理租约继续运行。

## 安装与运行

### 方式一：Windows 安装包（推荐）

从 [GitHub Releases](https://github.com/JQBuilds/SSHProxyBridge/releases) 下载最新版 `SSHProxyBridge-Setup-<version>-x64.exe`（可对照 `SHA256SUMS.txt` 校验完整性）：

- 默认安装路径：`D:\Program Files\SSH Proxy Bridge`（若本机无 D 盘，则自动回退到 `C:\Program Files\SSH Proxy Bridge`；安装向导支持自定义目录）。
- 安装后自动创建桌面与开始菜单快捷方式，并在 Windows「设置 → 应用」注册标准卸载项。
- 无需在 Windows 安装 Python，运行库已自包含打包。
- 升级覆盖或卸载时，**默认完整保留** `%APPDATA%\SSHProxyBridge` 中的服务器配置与已知主机指纹。

### 方式二：从源码运行

也可以直接从源码运行（或双击工作目录中的 `启动工具.cmd`）。升级前请从托盘退出旧版；关闭主窗口仍会保留后台连接。

## 版本更新与回滚

点击窗口右上角 **v1.0.0 · 更新**（或在“更多操作”菜单、系统托盘右键菜单点击 **检查更新**）打开版本管理器：

1. **官方来源校验**：仅允许 HTTPS 访问官方 GitHub Releases 渠道（`JQBuilds/SSHProxyBridge`）及其官方 Release 资产域名，拒绝非 HTTPS、非官方仓库路径或包含凭据的 URL。
2. **双重完整性校验**：下载前要求存在完整性摘要；下载后同时校验 `SHA256SUMS.txt`（SHA-256）与 `latest.yml`（SHA-512 及精确字节大小），并检查 Windows Authenticode 数字签名状态；任何校验不匹配会立即删除文件并拒绝安装。
3. **三步用户确认升级**：检查更新 → 下载并校验 → 自动备份配置并启动安装程序，**绝不静默后台安装**。
4. **自动备份与历史回滚**：启动安装程序前自动将 `profiles.json` 与 `known_hosts` 备份至 `%APPDATA%\SSHProxyBridge\backups\pre-update-*`，并记录更新事务 `update-transaction.json`。已校验的安装包归档至 `%APPDATA%\SSHProxyBridge\releases\<tag>\`，支持离线重装或一键回滚到历史版本。

## 快速上手

1. 打开本机代理软件，找到 **HTTP 或 Mixed 端口**。例如 `127.0.0.1:7890`，以软件实际设置为准。
2. 在工具中填写服务器地址、SSH 端口、用户名和登录方式。密码与密钥口令只用于本次连接，不会保存。
3. 点击 **连接服务器**。首次连接会显示服务器指纹；核对后确认。已保存的服务器指纹发生变化时会拒绝连接。
4. 点击 **开启代理**。本工具会在该用户目录部署 Bash 同步脚本，并建立服务器 `127.0.0.1:17890` 到本机代理的隧道。服务器端口可以自定义；若服务器拒绝转发且检测到原端口已有监听，会自动申请服务器分配空闲端口。成功后，界面、保存的配置、终端代理和勾选的 VS Code 集成都会使用实际端口，本机代理端口保持原值。
5. 对已经打开的远程 Bash 终端，点击 **复制同步命令**，在终端粘贴并执行一次：

   ```bash
   source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
   ```

6. 之后点击 **开启代理 / 恢复直连** 后，**先在终端按一次 Enter，再运行下载或安装命令**。新开的交互 Bash 终端在读取 `.bashrc` 后自动同步。
7. 可点击 **测试外网**，使用服务器上的 curl 通过隧道请求 `https://github.com` 的响应头，显示 HTTP 状态、首字节和总耗时，验证完整链路。此项是连通性检测，不是大文件测速；不会再下载整个页面，也不会阻塞后台租约续期。

## 固定代理入口（彻底解决常驻进程端口漂移与登录 502）

默认勾选代理设置中的 **固定代理入口（常驻进程免重启）**（支持服务器存在 `python3` 时自动启用）：

- 工具会在当前 SSH 用户目录部署轻量级回环中继 `~/.config/ssh-proxy-bridge/relay.py`，始终固定监听 `127.0.0.1:<服务器代理端口>`（例如 `17890`）。
- 底层 SSH 反向隧道则向 `sshd` 动态申请空闲临时端口，并由 `control.sh` 同步写入 `~/.config/ssh-proxy-bridge/tunnel`（同样受 45 秒租约保护，关闭代理或租约到期后自动停止转发）。
- **核心收益**：即使 SSH 断线重连、电脑休眠重启或原隧道端口冲突，对外暴露的代理地址永远保持 `127.0.0.1:17890` 不变。已在后台长期运行的 **Antigravity `language_server`（`--persistent_mode`）、VS Code / Codex 扩展与各类常驻进程**无需重启即可自动切到最新隧道，彻底避免旧端口失效引发的 `connect: connection refused` 与 OAuth 登录 `HTTP 502`。
- 若服务器未安装 `python3` 或固定端口已被其他非本工具程序占用，将自动平滑回退为直连隧道模式，并在日志中明确提示。

## 连接稳定性与转发性能

- 每 10 秒进行有响应的 SSH 检查；开启代理时同步续期，未开启代理时也检测静默断线。单次检查限时 6 秒（含命令确认与输出阶段），临时失败后每 2 秒重试，连续三次失败或传输已断开才重建连接。
- 本机代理暂时关闭或重启时保留 SSH 和监听隧道；本机状态灯仍会显示端口不可达，代理恢复后新请求可继续使用。
- 网络中断后显示“自动重连中”，最多自动尝试 5 次，等待间隔为 1、2、4、8、15 秒，另加每次连接耗时。成功后恢复原代理开关、隧道、租约及已勾选的 VS Code 集成；端口仍冲突时继续沿用自动分配机制。已经中断的下载或请求需要由下载器重试。
- 自动重连使用本次登录时保留在进程内存中的密码或密钥口令，手动断开、正常退出或重连最终失败后清除，不写入配置文件。重连仍核对已保存的主机指纹；认证失败或指纹变化时停止重试。点击“断开 SSH”或退出会取消重连。
- SSH 隧道操作也有超时保护，避免服务器不回应时一直卡在开启或关闭状态。另一会话释放代理管理权时停止自动重连，避免抢回该会话的代理。
- SSH 与本机代理连接启用 TCP 低延迟模式，转发读取批次调整为 256 KiB，SSH 接收窗口为 8 MiB。支持时优先协商 AES-GCM，保留其他加密算法的兼容回退；实际算法会写入连接日志。继续保留双向传输、TCP 半关闭及空闲长连接。

本机回环测试只能衡量桥接和加密开销，不能代表实际服务器线路或代理出口带宽。需要对实际下载地址，在同一时间分别测服务器直连、本机代理和服务器经过隧道三条路径，才能进一步定位上游线路变慢。SSH 的窗口与保活接口见 [Paramiko 官方文档](https://docs.paramiko.org/en/stable/api/transport.html)。

## 国内镜像自动分流

代理设置新增 **国内镜像直连**，新旧服务器配置默认开启。开启代理后，直连名单中的域名及其子域名不经过反向隧道，其他地址继续使用本机代理。

默认覆盖 ModelScope（包含下载子域名）、HF Mirror、清华、中科大、阿里云、腾讯云、华为云、上海交大、北外、南京大学、CERNET 等镜像，以及 npmmirror、Gitee 和部分中国内地 OSS 下载域名。不会将整个 `aliyuncs.com` 或所有 `.cn` 网站统一直连。

点击 **分流规则** 可以增删域名，每行一个；填写 `modelscope.cn` 即包含该域名和子域名，保存时自动规范为 `.modelscope.cn`。不要填写 `https://`、路径、端口或 `*`。可恢复默认名单，名单和开关随服务器配置保存；取消“国内镜像直连”会停用这份名单。修改规则后点击“保存配置”，再连接服务器并开启代理。

终端通过 `no_proxy` / `NO_PROXY` 分流，合并原有大小写两份直连名单；恢复直连或租约到期后，分别恢复它们原来的值，并保留期间手动改动。ModelScope、pip（Requests）和 curl 等遵循代理环境变量的程序可使用。勾选 VS Code / Codex 集成时，也会合并并管理远程 `http.noProxy`。

**升级后**：使用新版连接服务器并开启代理，在已有 Bash 终端重新执行一次“复制同步命令”，随后按 Enter。已经开始的模型下载要停止后重新启动；原下载目录和缓存可以保留。以后直接运行原来的下载命令即可，无需在每条命令前清除代理变量。

这是按域名名单执行的分流，不是自动判断国家或测速后选路，也不会在直连失败时自动重试代理。下载跳转到名单外的 CDN 时，程序若支持重新判断代理，则按新域名选路；可以把确认需要直连的 CDN 加入名单。不读取代理环境变量、显式指定代理或自行管理网络的程序需要单独配置；现有进程不会自动换线路。

## 镜像源管理

连接服务器后，点击左侧 **镜像源管理**。服务器需要 Python 3.8+，本功能在当前 SSH 用户目录部署一个仅依赖 Python 标准库的检查脚本，不要求 sudo，不安装软件。代理与 SSH 租约在检查期间继续维护。

### 查看配置与监测

- **发现环境**：列出常见的 Python、用户虚拟环境和 Conda 环境路径。也可以直接填写服务器上的解释器路径，例如 `~/modelscope-downloader-venv/bin/python` 或项目的 `.venv/bin/python`。
- **刷新配置**：读取所选解释器的 pip 配置及有关覆盖项；发现 Conda 时读取频道、配置层级及专用代理。显示 Hugging Face / ModelScope 的环境变量或默认站点、SDK 安装状态和按环境变量预计的线路。
- 兼容 Conda 输出的字符串地址和结构化 Channel 对象，包含默认频道、自定义频道及子频道。部分 Conda 配置无法解析时显示局部提示，保留 pip 和模型下载源的检查结果。
- **配置与覆盖项**：提示 `PIP_INDEX_URL`、`PIP_CONFIG_FILE`、额外索引、Conda 配置层级和专用代理等情况。地址中的账号密码、查询参数及常见密钥字段会遮盖，不会读取 Hugging Face 或 ModelScope 的登录令牌文件。
- 可勾选 **每 5 分钟刷新配置**；只在此页面打开且 SSH 连通时运行，关闭页面后停止。不会自动持续测速。
- **APT / Docker（只读）**：读取可访问的 APT `.list` / `.sources` 与 Docker 镜像配置；有权限且安装了 Docker 时，尝试读取运行中服务的镜像列表。磁盘配置和运行配置分别标明，不修改系统文件或重启服务。

检查通过新建交互 Bash 读取 `.bashrc`，再使用所选 Python。它不是正在使用的任意终端或下载进程的快照；已有终端、Conda 激活脚本和命令行参数可能不同。模型站点按环境变量与默认值推断，代码参数或 SDK 自定义配置可以覆盖它。选择 Python 会读取相应 pip 环境；Conda 检查使用发现的 Conda 可执行文件及所选环境前缀。

### 检测连接

点击源列表中的一行，可把该地址带入“连接检测”页面，也可以输入公开的模型文件或包文件地址。支持“按当前分流”“强制直连”“强制代理”，检测从服务器端发起。

“检测连接”最多读取 4 KB；“小样本测速”最多读取 256 KB，并请求对应 Range，即便服务端忽略 Range 也会限制客户端读取量并关闭响应。结果显示 HTTP 状态、最终跳转地址、预计线路、响应耗时及样本速度。HTTP 401/403 表示服务可达但拒绝访问；索引首页的小样本速度不能代表大文件最高带宽。检测不携带下载器的登录令牌，也不模拟 pip / Conda 的工具专用代理配置。强制代理需要本次 Bash 会话已配置 HTTP / Mixed 代理。

### 预览、切换与恢复

1. 在“切换与恢复”选择 pip 或 Conda，以及常用源；预设提供官方和清华 TUNA，也支持填写自定义 HTTPS 地址。
2. pip 可配置当前用户，或用户目录内的所选虚拟环境。Conda 修改当前用户 `~/.condarc` 的 `channels`，每行一个完整频道地址，其他配置由 Conda 自己的编辑器保留；Conda 未安装时不提供 YAML 写入。
3. 点击 **预览改动**，核对目标文件及差异，再点击 **应用并备份**。预览有效期 15 分钟；修改界面选项后需要重新预览。应用后自动刷新，核对是否存在其他覆盖项。
4. 在备份列表选择一条记录，点击 **恢复所选备份**。原文件不存在时恢复为不存在；原来存在时恢复原字节。若应用后文件又被改动，会停止恢复并保留最新文件，防止覆盖手动修改。选择多条历史备份时，应从最近一次修改开始逐次恢复。

pip 编辑保留无关设置和注释，不自动移除额外索引、不关闭证书校验。Conda 预设显示完整频道列表，应用会替换目标文件内原来的 `channels`；其他层级的频道仍可能合并，镜像是否同步所需频道需按实际检测。新增源必须为无账号密码、无查询参数的 HTTPS 地址。所有写入目标必须在当前用户目录内，原始备份和待应用内容以仅用户可读的文件保存在服务器，不发送到桌面。

服务器额外文件：

- `~/.config/ssh-proxy-bridge/mirrors_worker.py`：检查与配置脚本。
- `~/.config/ssh-proxy-bridge/mirror-plans/`：待应用的配置预览。
- `~/.config/ssh-proxy-bridge/mirror-backups/`：包含原始配置内容的恢复记录。
- `~/.config/ssh-proxy-bridge/mirror-write.lock`：操作互斥锁，进程退出时系统释放锁定。

参考：[pip 配置规则](https://pip.pypa.io/en/stable/topics/configuration/)、[Conda 配置命令](https://docs.conda.io/projects/conda/en/latest/commands/config.html)、[清华 PyPI](https://mirrors.tuna.tsinghua.edu.cn/help/pypi/)、[清华 Anaconda](https://mirrors.tuna.tsinghua.edu.cn/help/anaconda/)。

## VS Code / Codex 远程代理

连接前勾选代理设置里的 **同时配置 VS Code / Codex**，然后连接服务器、开启代理。该选项按服务器保存，旧配置默认不勾选。

软件会为标准 VS Code Remote SSH 写入当前 SSH 用户的 `~/.vscode-server/data/Machine/settings.json`：

```json
"http.proxy": "http://127.0.0.1:17890",
"http.useLocalProxyConfiguration": false,
"http.noProxy": ["localhost", "127.0.0.1", "::1", ".modelscope.cn"]
```

这里使用当前配置的**服务器代理端口**，端口变更后会自动对应。上面的直连名单仅为示例，实际会合并完整分流名单与已有的 `http.noProxy`。配置支持 JSON 注释、末尾逗号和 UTF-8 BOM，仅修改这三项，保留其他设置、注释和嵌套语言配置；格式错误或顶层键重复时停止操作，不覆盖原文件。首次修改现有文件前保存 `settings.json.ssh-proxy-bridge.backup`。

开启后，在远程 VS Code 按 `Ctrl+Shift+P` 执行 **Developer: Reload Window（重载窗口）**，再打开 Codex 登录。软件不会替你结束编辑器进程。保持代理桥和本机代理运行；更改后仍需要由编辑器及扩展支持并读取该设置。标准 VS Code 以外的 Cursor、Insiders、自定义 VS Code Server 安装目录暂不自动配置。

点击 **恢复直连**、正常断开 SSH、正常退出或移除自动配置，会恢复开启前的三项设置；原本不存在的键会移除。期间手动改动过的键保留，其他设置不受影响。正常恢复后仍需在 VS Code **重载窗口**，已运行的 Codex 进程不会自动更换代理。旧版仅管理两项的恢复记录同样可以恢复。

**恢复的是原设置，不一定是无代理。** 如果此前手动配置了本工具的隧道地址，该地址会作为原设置保留；需要关闭后直连时，先在 VS Code 远程设置中移除手动设置，再开启此功能。

**VS Code 配置不受 Bash 的 45 秒租约控制。** 异常退出或网络中断时，磁盘设置及已有扩展进程可能继续指向隧道；重新连接软件后点击 **恢复直连**，再重载远程 VS Code。恢复记录保存在 `~/.config/ssh-proxy-bridge/vscode-proxy.json`，在设置恢复成功前保留；再次勾选并开启时，也会先处理上次未完成的恢复。

本机代理不需要开启“允许局域网”。服务器通常不需要 root，也不需要安装代理客户端；需要 SSH 服务允许远程端口转发及 SFTP，并提供 Linux、Bash 和标准 shell 工具。

## 开关的实际范围

- 代理环境变量只影响**当前 SSH 用户、已加载脚本的 Bash 终端及之后启动且支持代理的程序**。
- 它不是整台服务器的 VPN，也不会改变服务器的默认路由或系统 DNS。
- 已经运行的程序、已有 VS Code 扩展进程、后台服务、`sudo`、Docker 守护进程和容器不会因点击开关而自动改变。VS Code / Codex 可勾选上面的集成选项，并在切换后重载窗口。
- 点击恢复直连后会恢复每个终端原有的代理变量。终端原来没有代理时恢复为未设置；如果原来配置过其他代理，则恢复那套配置。
- 工具开启后手动修改过的变量会被保留，关闭时不会强行覆盖。
- 如果登录 Bash 不读取 `.bashrc`，先执行上面的同步命令；定制启动文件存在提前 `return` / `exit` 时也可能需要手动加载。
- 当前版本支持**直连 SSH、密码认证、SSH 私钥、可用的 SSH Agent**。导入 SSH config 时读取 HostName/User/Port/IdentityFile；含 ProxyJump/ProxyCommand 的配置会跳过并提示。暂不支持多步 MFA、Zsh 自动集成和纯 SOCKS 端口。
- 同一远程用户同一时间使用一个活动配置。要更换本机代理端口或服务器配置，先断开 SSH 后编辑再连接。

## 后台与系统托盘

- 同一 Windows 用户只运行一个软件实例。最小化或隐藏到托盘后，再次点击快捷方式或重新启动程序会唤醒已有窗口，保留原来的 SSH、代理及连接动态；不会再多开窗口。不同发布目录的新版程序也共用这一限制。升级前仍需退出尚未支持此功能的旧版。
- 点击右上角 **×** 或按 Alt+F4 会隐藏主窗口，软件继续在后台运行，不断开已有 SSH、反向隧道或代理，也不中止正在进行的主窗口操作。
- 软件图标显示在 Windows 右下角系统托盘，可能位于 **^** 展开区域；可按 Windows 设置将它显示在任务栏通知区域。单击、双击图标或右键选择 **显示窗口** 可恢复界面。
- 右上角 **−** 仍是普通最小化，保留任务栏窗口。
- 真正结束程序，请右键托盘图标选择 **退出软件（断开连接）**，或在窗口更多菜单选择同名选项。软件会等待当前连接或镜像源操作完成，再按原流程恢复代理设置、释放隧道并断开 SSH；退出期间不会继续发起新的镜像配置刷新。
- 托盘悬浮提示与菜单显示当前连接状态。后台发生连接中断或操作失败时，按系统通知设置提示，详细信息保留在日志里。
- 系统托盘不可用时，关闭窗口会退回普通最小化，避免隐藏后找不到窗口；仍可从更多菜单退出。

后台运行仍依赖本机开机、网络连接及本机代理软件。关机、注销、休眠、强制结束进程或断网会影响连接；这不是独立于本机运行的服务器服务。启动此版本后，用托盘图标恢复窗口即可。

## 断线和退出

- 在托盘或更多菜单选择 **退出软件**，或点击 **断开 SSH** 时，先关闭代理状态并释放隧道；已同步的终端在下一次提示符时恢复。仅关闭主窗口不会执行这一步。
- 工具每 10 秒更新一次服务器端租约。异常退出、本机休眠或断网后，租约最长 **45 秒** 到期；已同步终端在到期后的下一次提示符时恢复。
- 旧进程和已经开始的网络请求不会被自动改成直连。
- 异常退出后也可以重新连接，点击 **恢复直连**，立即清除该用户的遗留代理状态，再在终端按一次 Enter。

## 保存与还原

本机配置保存在 `%APPDATA%/SSHProxyBridge/`：

- `profiles.json`：服务器配置、代理地址、密钥文件路径；不含密码或密钥口令。自动重连仅在本次运行内存中使用登录凭据。
- `known_hosts`：经用户确认的服务器公钥。也会读取用户已有的 `~/.ssh/known_hosts`。

服务器端修改仅位于当前用户目录：

- `~/.config/ssh-proxy-bridge/proxy.sh`：终端同步与恢复逻辑。
- `~/.config/ssh-proxy-bridge/control.sh`：开关与租约管理。
- `~/.config/ssh-proxy-bridge/state`：活动端口、租约与直连域名名单。
- `~/.config/ssh-proxy-bridge/vscode-proxy.json`：启用 VS Code 集成后的原设置与恢复记录，成功恢复后删除。
- `~/.vscode-server/data/Machine/settings.json`：勾选 VS Code 集成后管理其中三项代理设置；首次修改时保留同目录下的 `.ssh-proxy-bridge.backup` 备份。
- `~/.bashrc`：追加一段带标记的入口，不替换原内容；首次修改前保留 `~/.bashrc.ssh-proxy-bridge.backup`。

在更多菜单点击 **移除服务器自动配置** 会关闭代理，并从 `.bashrc` 移除本工具的入口，保留其他配置和备份。恢复脚本仍会保留，供已经打开的终端恢复变量。确认不再需要后可以自行删除 `~/.config/ssh-proxy-bridge` 和备份文件。

## 常见问题

**本机端口检测通过，服务器仍无法访问外网**：端口检测只说明有程序监听，不代表代理协议或出口有效。确认填写 HTTP / Mixed 端口；使用“测试外网”查看完整链路结果。

**服务器拒绝端口转发 / TCP forwarding request denied**：SSH 登录成功后，服务器仍可能拒绝创建反向隧道。新版会只读检查服务器该端口的监听状态，分别提示检测到监听、未检测到监听或检查失败；SSH 协议本身不提供具体拒绝原因，检查结果仅供定位。隧道申请或回环地址检查失败时，不部署 Bash 脚本或修改 VS Code 设置。

如果原端口已有监听，工具会自动通过 SSH 的端口 `0` 请求让服务器直接分配并绑定空闲端口，避免检测与绑定之间的竞争。只自动重试一次；未检测到监听、检查失败或 SSH 已断开时不会自动换端口。新端口同样需要通过回环监听检查，并遵循服务器的转发权限。若后续启用失败，会释放新隧道并恢复原端口；只有全部启用成功才更新界面和保存配置。已有占用端口的进程保持运行。若另一工具会话的代理租约仍有效，会提示先关闭旧会话或使用“恢复直连”。

先查看系统托盘是否仍有旧工具保持连接，或其他 SSH 隧道使用了同一服务器端口。关闭窗口只会隐藏到后台，需在旧工具中断开 SSH 或退出软件才能释放其隧道。也可断开当前 SSH，将 **服务器代理端口** 改成空闲端口（如 `17891`），保存后重新连接并开启代理；**本机代理端口** 仍使用代理软件的实际 HTTP / Mixed 端口。

若换端口仍失败，请管理员核对对当前用户生效的 `AllowTcpForwarding yes`（或 `remote`）、`DisableForwarding no`、允许 `127.0.0.1:所选端口` 的 `PermitListen`，并检查 `Match` 规则及登录密钥上的 `restrict`、`no-port-forwarding`、`permitlisten` 限制。工具只请求回环地址，并会检查 Linux 的监听地址；如 `GatewayPorts yes` 强制公开监听，会拒绝启用，请管理员改为 `no` 或 `clientspecified`。

**刚关闭代理，终端中的命令仍使用旧代理**：先按一次 Enter，让提示符同步环境，再执行命令。工具无法直接修改另一个已经运行的 shell 的环境。

**终端可以联网，远程 Codex 仍报登录 403**：勾选 VS Code / Codex 集成后重新开启代理，并在远程编辑器执行“重载窗口”。还需确认实际网络出口地区受服务支持；集成只配置代理，不改变服务地区限制。

**密钥登录失败**：选择 OpenSSH 私钥，不能选择 `.pub` 公钥。加密私钥需要填写密钥口令。Agent 需要在本机已正确配置。

**界面显示不完整**：较小窗口内表单区域可以滚动，连接开关和日志保持可见。

## 源码运行与打包

Python 3.10+，运行依赖 Paramiko 和 PySide6 Essentials。建议使用标准 Python，避免其他环境自带的 Qt / VC 运行库冲突：

```powershell
py -3.12 -m venv .venv-desktop
.\.venv-desktop\Scripts\python.exe -m pip install -r requirements.txt
.\.venv-desktop\Scripts\python.exe app.py
```

构建 Windows x64 NSIS 安装包及完整发布产物（含 `latest.yml`、`SHA256SUMS.txt`、`RELEASE_NOTES.md`、`INSTALL.md`、`KNOWN_ISSUES.md`）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-release.ps1
```

发布到 GitHub Releases（自动执行提交前敏感信息扫描、推送 `main` 分支与版本 Tag 并上传全部资产）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\publish-github-release.ps1
```

构建旧版单文件便携程序：`powershell -ExecutionPolicy Bypass -File .\build.ps1`。

## 许可证

本项目基于 [MIT License](LICENSE) 开源，详见 [CHANGELOG.md](CHANGELOG.md)。

测试：安装 pytest 后运行 `.\.venv-desktop\Scripts\python.exe -m pytest -q`。覆盖真实本地 SSH 握手与反向 TCP 转发、端口冲突、关闭清理、Bash 变量恢复、租约与提示符兼容性、远程配置文件保留，以及状态灯、实际端口检测、混合字体渲染和小窗口布局。Bash 测试需要 Git Bash 或 Linux Bash。测试环境不使用实际服务器凭据。

技术参考：[OpenSSH 反向转发](https://man.openbsd.org/ssh#R)、[Paramiko Transport](https://docs.paramiko.org/en/stable/api/transport.html)、[VS Code 远程连接限制](https://code.visualstudio.com/docs/remote/ssh#_known-limitations)。

分流参考：[curl 的 NO_PROXY 规则](https://everything.curl.dev/usingcurl/proxies/env.html)、[Requests 代理环境变量](https://requests.readthedocs.io/en/latest/user/advanced/#proxies)、[VS Code http.noProxy 定义](https://github.com/microsoft/vscode/blob/main/src/vs/platform/request/common/request.ts)、[OSS 地域端点](https://www.alibabacloud.com/help/zh/oss/user-guide/regions-and-endpoints)。
