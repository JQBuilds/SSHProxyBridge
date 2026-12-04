# SSH Proxy Bridge · macOS 安装与使用说明

## 系统要求
- **macOS 12 (Monterey) 及以上**（支持 Apple Silicon M1 / M2 / M3 / M4 与 Intel x64）
- 本机需运行支持 HTTP / Mixed 协议的代理软件（如 Clash Verge、Mihomo、Surge 等，常见端口 `127.0.0.1:7890` 或 `7897`）

---

## 方式一：直接下载 DMG 安装包（推荐）

每次推送版本 Tag 后，GitHub Actions 会自动在 macOS 构建 Apple Silicon（`arm64`）与 Intel（`x64`）安装包并上传至 [GitHub Releases](https://github.com/JQBuilds/SSHProxyBridge/releases)。

1. 前往 **GitHub Releases** 下载对应芯片的安装包：
   - **Apple Silicon（M1 / M2 / M3 / M4）**：`SSHProxyBridge-<version>-macOS-arm64.dmg`
   - **Intel Mac**：`SSHProxyBridge-<version>-macOS-x64.dmg`
2. （可选，推荐）校验 SHA-256 完整性，核对与同版本 `SHA256SUMS-macos-<arch>.txt` 一致：
   ```bash
   shasum -a 256 ~/Downloads/SSHProxyBridge-*-macOS-*.dmg
   ```
3. 双击打开 `.dmg`，将 **SSH Proxy Bridge.app** 拖入右侧 **Applications（应用程序）** 文件夹。
4. **首次打开解除 macOS 未知开发者拦截（Gatekeeper）**：
   开源构建未附加付费 Apple Developer ID 商业公证证书，首次双击可能提示“无法打开”或“已损坏”。在终端执行一次以下命令清除隔离属性即可正常启动：
   ```bash
   xattr -cr "/Applications/SSH Proxy Bridge.app"
   ```
   （也可在「系统设置 → 隐私与安全性」底部点击 **仍要打开**。）

---

## 方式二：在 macOS 本地从源码运行或自行打包 DMG

如果希望直接从源码运行，或自己本地编译 `.dmg`：

### 1. 运行源码
```bash
git clone https://github.com/JQBuilds/SSHProxyBridge.git
cd SSHProxyBridge
python3 -m venv .venv-macos
source .venv-macos/bin/activate
pip install -r requirements.txt
python3 app.py
```

### 2. 本地打包 `.app` 与 `.dmg`
```bash
source .venv-macos/bin/activate
pip install "pyinstaller>=6,<7"
chmod +x scripts/build-macos.sh
./scripts/build-macos.sh
```
构建完成后，安装包与校验文件位于 `releases/v<version>/` 目录：
- `SSHProxyBridge-<version>-macOS-<arch>.dmg`
- `latest-mac-<arch>.yml`
- `SHA256SUMS-macos-<arch>.txt`

---

## macOS 使用细节与数据路径

- **配置与备份目录**：`~/Library/Application Support/SSHProxyBridge/`
  - `profiles.json`：服务器配置（不含密码与私钥口令）
  - `settings.json`：语言、主题与开机自启设置
  - `known_hosts`：已确认的服务器主机指纹
  - `backups/`：更新前的自动配置备份
  - `releases/`：本地版本归档（支持回滚）
- **开机自启**：在软件 **设置中心 → 通用与外观** 勾选「开机自动启动」，会自动在 `~/Library/LaunchAgents/com.jqbuilds.sshproxybridge.plist` 注册登录项（以 `--minimized` 静默隐藏到菜单栏运行）；取消勾选即自动删除该 plist。
- **菜单栏后台运行**：点击窗口关闭按钮会隐藏至顶部菜单栏图标，SSH 隧道与代理保持运行；从菜单栏图标右键选择「退出软件（断开连接）」才会安全断开并退出。
- **快捷键**：`Cmd + ,`（或 `Ctrl + ,`）快速打开设置中心。
- **检查更新**：点击窗口右上角版本按钮或菜单栏「检查更新」，软件会自动匹配当前 Mac 架构的 `.dmg` 并完成 SHA-256 / SHA-512 双重校验后打开挂载安装包。

---

## 卸载
1. 从顶部菜单栏右键退出 **SSH Proxy Bridge**。
2. 如开启过开机自启，先在设置中关闭，或删除 `~/Library/LaunchAgents/com.jqbuilds.sshproxybridge.plist`。
3. 将 `/Applications/SSH Proxy Bridge.app` 移至废纸篓即可；用户配置保留在 `~/Library/Application Support/SSHProxyBridge/`，如需彻底清除可手动删除该目录。
