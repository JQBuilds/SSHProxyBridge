param(
  [string]$Version = '',
  [string]$Repo = 'JQBuilds/SSHProxyBridge'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$gh = 'C:\Program Files\GitHub CLI\gh.exe'
if (-not (Test-Path -LiteralPath $gh)) { throw "GitHub CLI not found at $gh" }

$py = Join-Path $root '.venv-desktop\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }

if (-not $Version) {
  $Version = (& $py -c "import version; print(version.APP_VERSION)").Trim()
}
$tag = if ($Version.StartsWith('v')) { $Version } else { "v$Version" }
$verNum = $tag.TrimStart('v')
$relDir = Join-Path $root "releases\$tag"

if (-not (Test-Path -LiteralPath $relDir)) {
  throw "Release directory not found: $relDir. Run scripts/build-release.ps1 first."
}

Write-Host '=== 1. Pre-Upload Security & Secret Scan ==='
$env:SPB_SCAN_ROOT = $root
$scanScript = @'
import os, re, subprocess, sys
from pathlib import Path

repo = Path(os.environ["SPB_SCAN_ROOT"])
raw_files = subprocess.check_output(["git", "-C", str(repo), "-c", "core.quotepath=false", "ls-files", "-z"]).decode("utf-8")
files = [f for f in raw_files.split("\0") if f]
bad_ext = {".sqlite", ".sqlite3", ".dpapi", ".jsonl", ".log", ".bak", ".key", ".pem", ".pfx", ".exe", ".zip"}
bad = [f for f in files if any(f.lower().endswith(e) for e in bad_ext) or ".env" in f.lower()]
if bad:
    print("BLOCKED: sensitive/binary files tracked in git:", bad)
    sys.exit(1)
pats = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{25,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)c:[\\/]users[\\/][a-z0-9._-]+"),
    re.compile(r"\b10\.170\.\d+\.\d+\b"),
]
for rel in files:
    p = repo / rel
    if p.suffix.lower() in {".png", ".ico"}:
        continue
    txt = p.read_text(encoding="utf-8", errors="ignore")
    for pat in pats:
        m = pat.search(txt)
        if m:
            print(f"BLOCKED: secret/user-path pattern in {rel}: {m.group(0)[:20]}...")
            sys.exit(1)
print(f"Security scan OK across {len(files)} tracked files.")
'@
$scanScript | & $py -
if ($LASTEXITCODE -ne 0) { throw 'Pre-upload security scan failed!' }

Write-Host "=== 2. Push Git Branch & Tag ($tag) ==="
git -c credential.helper= -c 'credential.helper=!"C:/Program Files/GitHub CLI/gh.exe" auth git-credential' push -u origin main
if ($LASTEXITCODE -ne 0) { throw 'git push main failed' }

$existingTag = git tag -l $tag
if (-not $existingTag) {
  git tag -a $tag -m "SSH Proxy Bridge $tag"
}
git -c credential.helper= -c 'credential.helper=!"C:/Program Files/GitHub CLI/gh.exe" auth git-credential' push origin $tag
if ($LASTEXITCODE -ne 0) { throw "git push tag $tag failed" }

Write-Host "=== 3. Publish GitHub Release ($Repo @ $tag) ==="
$assets = @(
  (Join-Path $relDir "SSHProxyBridge-Setup-$verNum-x64.exe"),
  (Join-Path $relDir 'latest.yml'),
  (Join-Path $relDir 'SHA256SUMS.txt'),
  (Join-Path $relDir 'RELEASE_NOTES.md'),
  (Join-Path $relDir 'INSTALL.md'),
  (Join-Path $relDir 'KNOWN_ISSUES.md')
)
foreach ($a in $assets) {
  if (-not (Test-Path -LiteralPath $a)) { throw "Missing required release asset: $a" }
}

& $gh release create $tag @assets --repo $Repo --title "SSH Proxy Bridge $tag" --notes-file (Join-Path $relDir 'RELEASE_NOTES.md')
if ($LASTEXITCODE -ne 0) { throw 'gh release create failed' }

& $gh release view $tag --repo $Repo --json tagName,url,assets
