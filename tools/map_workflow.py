"""
SWC WORKFLOW MAPPER v1.0
Full system discovery — dumps entire factory structure to WORKFLOW.md
READ-ONLY — does not modify any source file.

Usage:  python tools\map_workflow.py
Output: C:\SWC\WORKFLOW.md
"""
import os, sys, json, re, ast
from pathlib import Path
from datetime import datetime
from collections import Counter

BASE = Path(r"C:\SWC")
OUT = BASE / "WORKFLOW.md"
lines = []

def L(s=""):
    lines.append(s)

def header(s):
    L()
    L(f"# {s}")
    L()

def sub(s):
    L()
    L(f"## {s}")
    L()

def safe_read(p, limit=None):
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
        return t if not limit else t[:limit]
    except Exception as e:
        return f"<read error: {e}>"

# ============ START ============
L(f"# SWC WORKFLOW — Complete System Map")
L(f"Generated: {datetime.now().isoformat()}")
L(f"Base: {BASE}")
L(f"Python: {sys.version.split()[0]}")
L(f"CWD: {os.getcwd()}")

# ---- ENV VARS ----
header("ENVIRONMENT VARIABLES")
for k in sorted(os.environ.keys()):
    if any(x in k.upper() for x in ("SWC", "PYTHON", "GEMINI", "GROQ", "DEEPSEEK", "MISTRAL", "OPENROUTER", "NVIDIA", "PIXABAY", "PEXELS", "YOUTUBE", "TELEGRAM")):
        v = os.environ[k]
        if "KEY" in k.upper() or "TOKEN" in k.upper() or "SECRET" in k.upper() or "PASSWORD" in k.upper():
            v = v[:8] + "..." + v[-4:] if len(v) > 12 else "***"
        L(f"- `{k}` = `{v}`")

# ---- DIRECTORY TREE ----
header("DIRECTORY STRUCTURE (3 levels)")
def tree(path, prefix="", depth=0):
    if depth > 2:
        return
    skip = {"venv", "__pycache__", ".git", "node_modules", ".vscode", "cache", ".idea", ".mypy_cache", ".pytest_cache"}
    try:
        entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except (PermissionError, FileNotFoundError):
        return
    for e in entries:
        if e.name in skip or e.name.startswith("."):
            continue
        icon = "📁" if e.is_dir() else "📄"
        L(f"{prefix}{icon} {e.name}")
        if e.is_dir():
            tree(e, prefix + "  ", depth + 1)

L("```")
tree(BASE)
L("```")

# ---- SCRIPTS INVENTORY ----
header("SCRIPTS INVENTORY")
for folder in ("factory", "scripts", "tools"):
    root = BASE / folder
    if not root.exists():
        continue
    py_files = sorted(root.glob("*.py"))
    sub(f"{folder}/ ({len(py_files)} scripts)")
    for py in py_files:
        src = safe_read(py)
        size_kb = len(src) // 1024
        try:
            tree_node = ast.parse(src)
            doc = (ast.get_docstring(tree_node) or "").strip().split("\n")[0][:100]
            funcs = [n.name for n in tree_node.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")][:6]
            classes = [n.name for n in tree_node.body if isinstance(n, ast.ClassDef)][:4]
        except SyntaxError as e:
            doc = f"<syntax error: {e}>"
            funcs, classes = [], []
        except Exception as e:
            doc = f"<parse error: {e}>"
            funcs, classes = [], []
        L()
        L(f"**`{py.name}`** ({size_kb} KB)")
        L(f"- Doc: {doc or '(none)'}")
        if classes:
            L(f"- Classes: {', '.join(classes)}")
        if funcs:
            L(f"- Functions: {', '.join(funcs)}")

# ---- V13 STAGE EXTRACTION ----
header("PIPELINE STAGES — extracted from v13.py")
v13_path = BASE / "factory" / "v13.py"
if v13_path.exists():
    v13_src = safe_read(v13_path)
    # Find stage definitions
    stage_refs = re.findall(r'["\']([12]\d?[a-z]?_\w+\.py)["\']', v13_src)
    unique = list(dict.fromkeys(stage_refs))
    L(f"Scripts referenced by v13.py ({len(unique)} total):")
    for u in unique:
        L(f"- `{u}`")
    # Find STAGE_ constants
    L()
    L("Stage constants:")
    for m in re.finditer(r'^(STAGE_\w+)\s*=\s*(.+)$', v13_src, re.MULTILINE):
        L(f"- `{m.group(1)}` = {m.group(2)[:120]}")
    # Find config keys
    cfg_keys = re.findall(r'cfg\[[\'"]([^\'"]+)[\'"]\]', v13_src)
    L()
    L(f"Config keys referenced: {', '.join(dict.fromkeys(cfg_keys))}")
else:
    L("❌ v13.py not found")

# ---- CONFIG FILES ----
header("CONFIGURATION FILES")
for cfg_name in ("config.yaml", "config_video3.yaml"):
    cfg_path = BASE / "factory" / cfg_name
    if cfg_path.exists():
        sub(cfg_path.name)
        content = safe_read(cfg_path)
        L("```yaml")
        L(content[:5000])
        if len(content) > 5000:
            L(f"# ... truncated ({len(content)} total chars)")
        L("```")
    else:
        L(f"❌ {cfg_name} not found")

# ---- VAULT / ASSETS ----
header("VAULT / ASSETS")
vault = BASE / "vault"
if vault.exists():
    for subfolder in sorted(vault.iterdir()):
        if subfolder.is_dir():
            files = list(subfolder.rglob("*"))
            fcount = sum(1 for f in files if f.is_file())
            size = sum(f.stat().st_size for f in files if f.is_file()) // (1024*1024)
            L(f"- `{subfolder.name}/` — {fcount} files, {size} MB")
else:
    L("❌ vault/ not found")

# ---- RECENT WORKING FOLDERS ----
header("RECENT WORKING FOLDERS (top 3)")
working = BASE / "working"
if working.exists():
    folders = sorted(
        [d for d in working.iterdir() if d.is_dir()],
        key=lambda d: d.stat().st_mtime, reverse=True
    )[:3]
    for f in folders:
        L()
        L(f"### `{f.name}`")
        files = sorted(f.iterdir(), key=lambda x: (x.is_file(), x.name))
        for item in files:
            if item.is_file():
                size = item.stat().st_size
                size_str = f"{size//1024//1024} MB" if size > 1024*1024 else f"{size//1024} KB"
                L(f"- {item.name} ({size_str})")
            else:
                L(f"- 📁 {item.name}/")
else:
    L("❌ working/ not found")

# ---- UPLOAD / PUBLISH SCRIPTS ----
header("UPLOAD / PUBLISH SYSTEMS")
upload_scripts = []
for candidate in BASE.rglob("*.py"):
    if any(x in candidate.name.lower() for x in ("upload", "publish", "youtube", "telegram", "notify", "bot")):
        if "venv" not in str(candidate).lower() and "backup" not in str(candidate).lower():
            upload_scripts.append(candidate)
if upload_scripts:
    for u in upload_scripts:
        L(f"- `{u.relative_to(BASE)}`")
        src = safe_read(u, 2000)
        L(f"  Preview: {src[:300].replace(chr(10), ' ')}")
else:
    L("(no upload script detected — if you have one, tell me filename)")

# ---- API PROVIDERS ----
header("API PROVIDERS (from config + imports)")
all_py_src = ""
for py in BASE.rglob("*.py"):
    if "venv" in str(py).lower() or "backup" in str(py).lower():
        continue
    all_py_src += safe_read(py) + "\n"
providers = [
    ("Groq", "groq"),
    ("Gemini", "gemini"),
    ("DeepSeek", "deepseek"),
    ("OpenRouter", "openrouter"),
    ("Mistral", "mistral"),
    ("NVIDIA", "nvidia"),
    ("SambaNova", "sambanova"),
    ("Pixabay", "pixabay"),
    ("Pexels", "pexels"),
    ("Coverr", "coverr"),
    ("Edge TTS", "edge_tts"),
    ("FFmpeg", "ffmpeg"),
]
for name, keyword in providers:
    count = all_py_src.lower().count(keyword.lower())
    status = "✅" if count > 0 else "—"
    L(f"- {status} {name} — {count} references")

# ---- KNOWN ISSUES / BUGS ----
header("KNOWN ISSUES / BUG FILES")
bugs_files = []
for name in ("BUGS.md", "TODO.md", "KNOWN_ISSUES.md", "NOTES.md"):
    p = BASE / name
    if p.exists():
        bugs_files.append(p)
if bugs_files:
    for b in bugs_files:
        sub(b.name)
        L(safe_read(b)[:3000])
else:
    L("(no BUGS.md / TODO.md found — bugs are tracked in chat only)")

# ---- BACKUPS ----
header("BACKUP FILES (recent)")
backups = sorted(BASE.rglob("*.bak"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
if backups:
    for b in backups:
        try:
            L(f"- `{b.relative_to(BASE)}` ({b.stat().st_size//1024} KB)")
        except Exception:
            pass
else:
    L("(no .bak files found)")

# ---- SUMMARY STATS ----
header("SUMMARY STATISTICS")
all_files = [f for f in BASE.rglob("*") if f.is_file() and "venv" not in str(f).lower()]
py_count = sum(1 for f in all_files if f.suffix == ".py")
L(f"- Total files (excl venv): {len(all_files)}")
L(f"- Python scripts: {py_count}")
L(f"- Working folders: {len(list((BASE / 'working').glob('*'))) if (BASE / 'working').exists() else 0}")
L(f"- Map generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

# ============ WRITE ============
OUT.write_text("\n".join(lines), encoding="utf-8")
print(f"✅ WORKFLOW.md written: {OUT}")
print(f"   Size: {OUT.stat().st_size // 1024} KB")
print(f"   Lines: {len(lines)}")
print()
print("=== NEXT STEP ===")
print("Paste WORKFLOW.md content in chat. I'll have full permanent context.")
print("Or open it: notepad C:\\SWC\\WORKFLOW.md")