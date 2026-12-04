"""
Extract all code needed for 4 complex fixes into EXTRACT.md.
Read-only. No modifications. Safe to run.
"""
from pathlib import Path
import ast
import re

BASE = Path(r"C:\SWC")
OUT = BASE / "EXTRACT.md"
SECTIONS = []  # (name, size_bytes)

def record(name, size):
    SECTIONS.append((name, size))


def extract_function(src, func_name):
    """Extract function source by AST."""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return f"<parse error: {e}>"
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            s, e = node.lineno - 1, node.end_lineno
            return "\n".join(src.split("\n")[s:e])
    return None


def extract_assignment(src, var_name):
    """Extract top-level `var_name = ...` (handles dicts)."""
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return f"<parse error: {e}>"
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == var_name:
                    s, e = node.lineno - 1, node.end_lineno
                    return "\n".join(src.split("\n")[s:e])
    return None


def extract_around(src, marker, before=20, after=60, max_hits=1):
    """Return numbered context around marker."""
    lines_src = src.split("\n")
    hits = 0
    chunks = []
    for i, line in enumerate(lines_src):
        if marker in line:
            s = max(0, i - before)
            e = min(len(lines_src), i + after)
            chunk = "\n".join(f"{j+1:5d}| {lines_src[j]}" for j in range(s, e))
            chunks.append(f"--- line {i+1} ---\n{chunk}")
            hits += 1
            if hits >= max_hits:
                break
    return "\n\n".join(chunks) if chunks else None


def dump(name, content):
    """Return formatted section block."""
    if not content:
        record(name, 0)
        return f"\n# {name}\n\n(NOT FOUND)\n"
    record(name, len(content))
    return f"\n# {name}\n\n```\n{content}\n```\n"


# ============ BUILD OUTPUT ============
lines = []
def add(s):
    lines.append(s)


add("# EXTRACT — 4 Complex Fixes")
add("")
add("All code needed for:")
add("  Fix 1: Hindi SRT long cue split")
add("  Fix 2: SEO description truncation fallback")
add("  Fix 3: Audio loudnorm pass")
add("  Fix 4: 15 'cannot unpack' validators")
add("")

# ===== SECTION 1: 21b_srt_hindi.py =====
p = BASE / "scripts" / "21b_srt_hindi.py"
if p.exists():
    add(dump("SECTION 1: scripts/21b_srt_hindi.py (FULL)", p.read_text(encoding="utf-8")))
else:
    add(dump("SECTION 1: scripts/21b_srt_hindi.py", None))

# ===== SECTION 2: 01_generate_script.py — targeted =====
p = BASE / "scripts" / "01_generate_script.py"
if p.exists():
    src = p.read_text(encoding="utf-8")
    add("\n# SECTION 2: scripts/01_generate_script.py — targeted sections\n")

    # 2.1 — where description written to seo.txt
    block = extract_around(src, 'DESCRIPTION:', before=25, after=40)
    add(dump("2.1 — SEO write (around 'DESCRIPTION:')", block))

    # 2.2 — PACKAGE_SYSTEM prompt
    block = extract_around(src, 'PACKAGE_SYSTEM =', before=2, after=180)
    add(dump("2.2 — PACKAGE_SYSTEM prompt", block))

    # 2.3 — all seo/description assignment contexts
    lines_src = src.split("\n")
    contexts = []
    for i, line in enumerate(lines_src):
        stripped = line.strip()
        if ('"seo"' in line or "'seo'" in line) and '=' in line and 'get(' not in line:
            s = max(0, i - 5)
            e = min(len(lines_src), i + 15)
            contexts.append(
                f"--- line {i+1} ---\n" +
                "\n".join(f"{j+1:5d}| {lines_src[j]}" for j in range(s, e))
            )
            if len(contexts) >= 3:
                break
    add(dump("2.3 — 'seo' assignments (3 max)", "\n\n".join(contexts) if contexts else None))
else:
    add(dump("SECTION 2: scripts/01_generate_script.py", None))

# ===== SECTION 3: 07c_assemble_universal.py FULL =====
p = BASE / "scripts" / "07c_assemble_universal.py"
if p.exists():
    add(dump("SECTION 3: scripts/07c_assemble_universal.py (FULL)", p.read_text(encoding="utf-8")))
else:
    add(dump("SECTION 3: scripts/07c_assemble_universal.py", None))

# ===== SECTION 4: 10b_v6_final.py FULL =====
p = BASE / "scripts" / "10b_v6_final.py"
if p.exists():
    add(dump("SECTION 4: scripts/10b_v6_final.py (FULL)", p.read_text(encoding="utf-8")))
else:
    add(dump("SECTION 4: scripts/10b_v6_final.py", None))

# ===== SECTION 5: factory/validate.py — targeted =====
p = BASE / "factory" / "validate.py"
if p.exists():
    src = p.read_text(encoding="utf-8")
    add("\n# SECTION 5: factory/validate.py — targeted\n")

    # 5.1 — COMPLIANCE_VALIDATORS dict
    add(dump("5.1 — COMPLIANCE_VALIDATORS dict", extract_assignment(src, "COMPLIANCE_VALIDATORS")))

    # 5.2 — _safe_call_validator helper
    add(dump("5.2 — _safe_call_validator helper", extract_function(src, "_safe_call_validator")))

    # 5.3 — call sites (validate.py + v13.py + director)
    call_contexts = []
    for path in [BASE / "factory" / "validate.py",
                 BASE / "factory" / "v13.py",
                 BASE / "scripts" / "14_director_review.py"]:
        if not path.exists():
            continue
        sub = path.read_text(encoding="utf-8")
        lines_sub = sub.split("\n")
        hits = 0
        for i, line in enumerate(lines_sub):
            if "COMPLIANCE_VALIDATORS" in line and "COMPLIANCE_VALIDATORS =" not in line:
                s = max(0, i - 12)
                e = min(len(lines_sub), i + 25)
                ctx = "\n".join(f"{j+1:5d}| {lines_sub[j]}" for j in range(s, e))
                call_contexts.append(f"=== {path.name} line {i+1} ===\n{ctx}")
                hits += 1
                if hits >= 1:
                    break
    add(dump("5.3 — COMPLIANCE_VALIDATORS call sites", "\n\n".join(call_contexts) if call_contexts else None))

    # 5.4 — 16 validator functions
    BROKEN = [
        "validate_truth_rule",
        "validate_financial_terms",
        "validate_attribution",
        "validate_open_loops",
        "validate_information_density",
        "validate_visual_storytelling",
        "validate_music_cues",
        "validate_sound_design",
        "validate_climax_silence",
        "validate_subtitle_style",
        "validate_motion_design",
        "validate_color_grade",
        "validate_graphic_palette",
        "validate_data_visualization",
        "validate_upload_metadata",
        "validate_srt",
    ]
    add("\n# 5.4 — 16 validator functions\n")
    total_size = 0
    for fn in BROKEN:
        block = extract_function(src, fn)
        size = len(block) if block else 0
        total_size += size
        record(f"5.4 {fn}", size)
        add(f"\n## {fn}\n")
        if block:
            add(f"```\n{block}\n```\n")
        else:
            add("(NOT FOUND)\n")
else:
    add(dump("SECTION 5: factory/validate.py", None))

# ===== HEADER SUMMARY =====
header = []
header.append(f"# EXTRACT FILE — size summary")
header.append("")
total = 0
for name, size in SECTIONS:
    kb = size / 1024
    total += size
    header.append(f"  {name:55s} {kb:7.1f} KB")
header.append(f"\n  TOTAL                                           {total/1024:7.1f} KB")
header.append("")

# ============ WRITE ============
final = "\n".join(header + ["=" * 70] + lines)
OUT.write_text(final, encoding="utf-8")
print(f"OK: {OUT}")
print(f"   Size: {OUT.stat().st_size // 1024} KB")
print(f"   Sections: {len(SECTIONS)}")
print()
print("Section breakdown:")
for name, size in SECTIONS:
    print(f"  {name:55s} {size/1024:6.1f} KB")