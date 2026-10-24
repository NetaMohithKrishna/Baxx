#!/usr/bin/env python3
"""Read-only project audit. Usage:
    python3 audit.py               # full report
    python3 audit.py --detail FILE # inspect one file
"""
import ast, sys, importlib.util
from pathlib import Path
from collections import defaultdict, Counter

SKIP_DIRS = {".venv-trial",".venv",".git","__pycache__","intent-test","agent-sandbox","mini-review-test","node_modules"}
SKIP_NAMES = {"audit.py","verify_all.py"}
STDLIB = set(sys.stdlib_module_names)

def collect(root="."):
    files=[]
    for p in Path(root).rglob("*.py"):
        parts=set(p.parts)
        if parts & SKIP_DIRS: continue
        if p.name in SKIP_NAMES: continue
        if p.name.startswith("."): continue
        if ".before-" in p.name: continue
        if p.name.startswith("test_"): continue
        files.append(p)
    return sorted(files)

def analyze(p):
    try: src = p.read_text(encoding="utf-8")
    except Exception as e: return {"err":str(e)}
    try: tree = ast.parse(src)
    except SyntaxError as e: return {"err":f"SYNTAX:{e}","src":src}
    imports=set(); flags=[]
    for n in ast.walk(tree):
        if isinstance(n,ast.Import):
            for a in n.names: imports.add(a.name.split(".")[0])
        elif isinstance(n,ast.ImportFrom):
            if n.module and n.level==0: imports.add(n.module.split(".")[0])
    if "Path.home()" in src: flags.append("Path.home()")
    if "stderr=subprocess.DEVNULL" in src: flags.append("stderr-DEVNULL")
    if "TODO" in src or "FIXME" in src: flags.append("TODO")
    if "except Exception:\n        pass" in src or "except:\n        pass" in src: flags.append("silent-pass")
    if "SemanticRouter" in src: flags.append("SemanticRouter-import")
    if "semantic_router" in src: flags.append("semantic_router")
    lines=src.count("\n")+1
    if lines>400: flags.append(f"LARGE({lines})")
    classes=[n.name for n in tree.body if isinstance(n,ast.ClassDef)]
    funcs=[n.name for n in tree.body if isinstance(n,ast.FunctionDef) and not n.name.startswith("_")]
    return {"lines":lines,"imports":imports,"classes":classes,"funcs":funcs,"flags":flags}

def report(files):
    data={p:analyze(p) for p in files}
    total=len(files); lines=sum(d.get("lines",0) for d in data.values())
    print(f"\n=== INVENTORY: {total} files, {lines} lines ===\n")

    print("=== FLAGS ===")
    flagged=[(p,d["flags"]) for p,d in data.items() if d.get("flags")]
    if not flagged: print("  (none)")
    for p,fl in sorted(flagged):
        print(f"  {p}: {', '.join(fl)}")

    print("\n=== SEMANTIC ROUTER USAGE ===")
    sr=[(p,d) for p,d in data.items() if "semantic_router" in d.get("imports",set())]
    if not sr: print("  (no file imports semantic_router)")
    for p,d in sr:
        print(f"  {p}")
        for n in ast.walk(ast.parse(p.read_text())):
            if isinstance(n,ast.ImportFrom) and n.module and "semantic" in n.module:
                print(f"    from {n.module} import {', '.join(a.name for a in n.names)}")

    print("\n=== THIRD-PARTY IMPORTS (non-stdlib, non-local) ===")
    tp=Counter()
    for p,d in data.items():
        for mod in d.get("imports",set()):
            if mod in STDLIB: continue
            if mod in ("core","tools","services","baxx"): continue
            if mod.startswith("_"): continue
            tp[mod]+=1
    for mod,n in sorted(tp.items(), key=lambda x:(-x[1],x[0])):
        print(f"  {n:3d}  {mod}")

    print("\n=== baxx.py IMPORTS ===")
    baxx=Path("baxx.py")
    if baxx.exists():
        for mod in sorted(data[baxx].get("imports",set()) if baxx in data else []):
            print(f"  {mod}")

    print("\n=== PUBLIC API PER FILE ===")
    for p in files:
        d=data[p]
        if not d.get("classes") and not d.get("funcs"): continue
        parts=[]
        if d["classes"]: parts.append("C: "+", ".join(d["classes"]))
        if d["funcs"]:   parts.append("F: "+", ".join(d["funcs"]))
        print(f"  {p}")
        print(f"    {' | '.join(parts)}")

def detail(path):
    p=Path(path)
    if not p.exists(): print(f"not found: {p}"); return
    d=analyze(p)
    print(f"\n=== {p} ===")
    print(f"lines     : {d.get('lines','?')}")
    print(f"classes   : {d.get('classes',[])}")
    print(f"functions : {d.get('funcs',[])}")
    print(f"imports   : {sorted(d.get('imports',set()))}")
    print(f"flags     : {d.get('flags',[])}")
    print("\n--- FULL SOURCE ---")
    print(p.read_text())

if __name__=="__main__":
    if len(sys.argv)>=3 and sys.argv[1]=="--detail":
        detail(sys.argv[2])
    else:
        report(collect())
