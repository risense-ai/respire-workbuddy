#!/usr/bin/env python3
"""respire 连接器 · 提交前自检

查四层，任一层不过就是审核会被打回的地方：
    1. 包结构     —— connector-meta.json / mcp.json / icon / skills 齐，且技能名与目录名一致
    2. 市场条目   —— connector-meta.json 必填字段（官方要求：中英名/描述/示例/type）
    3. MCP 契约  —— streamableHttp 与 Bearer 头、独立助手版本及真实账户状态
    4. 打包       —— 打成 zip 后顶层必须是 connector-meta.json（不能多一层目录）

用法：
    python3 connector/validate_connector.py            # 全检（会真跑 status 探活）
    python3 connector/validate_connector.py --offline  # 不跑外部命令，只查静态
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import zipfile

SRC = os.path.dirname(os.path.abspath(__file__))
ok_n = 0
fail: list[str] = []


def ok(msg: str) -> None:
    global ok_n
    ok_n += 1
    print(f"  ✓ {msg}")


def bad(msg: str) -> None:
    fail.append(msg)
    print(f"  ✗ {msg}")


def load(name: str):
    p = os.path.join(SRC, name)
    if not os.path.isfile(p):
        bad(f"缺文件 {name}")
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        bad(f"{name} 不是合法 JSON：{e}")
        return None


def check_layout() -> None:
    print("[1/4] 包结构")
    for rel in ("connector-meta.json", "mcp.json", "icon.svg"):
        if os.path.isfile(os.path.join(SRC, rel)):
            ok(rel)
        else:
            bad(f"缺 {rel}")

    skills_dir = os.path.join(SRC, "skills")
    if not os.path.isdir(skills_dir):
        bad("缺 skills/ 目录")
        return
    names = [d for d in os.listdir(skills_dir) if os.path.isdir(os.path.join(skills_dir, d))]
    if not names:
        bad("skills/ 下没有技能目录")
        return
    for d in names:
        md = os.path.join(skills_dir, d, "SKILL.md")
        if not os.path.isfile(md):
            bad(f"skills/{d} 缺 SKILL.md")
            continue
        head = open(md, encoding="utf-8").read(800)
        m = re.search(r"^---\s*\n(.*?)\n---", head, re.S)
        if not m:
            bad(f"skills/{d}/SKILL.md 缺 frontmatter")
            continue
        fm = m.group(1)
        nm = re.search(r"^name:\s*(\S+)", fm, re.M)
        desc = re.search(r"^description:\s*(.+)", fm, re.M)
        if not nm:
            bad(f"skills/{d} frontmatter 缺 name")
        elif nm.group(1) != d:
            bad(f"skills/{d} 目录名与 frontmatter.name({nm.group(1)}) 不一致")
        else:
            ok(f"技能 {d}（name 与目录一致）")
        if not desc or len(desc.group(1).strip()) < 20:
            bad(f"skills/{d} 的 description 太短，模型选不中它")
        else:
            ok(f"技能 {d} description {len(desc.group(1))} 字")


def check_meta(meta) -> None:
    print("[2/4] 市场条目 connector-meta.json")
    if not meta:
        return
    required = ("name", "name_en", "description", "description_zh", "description_en",
                "source", "type", "version", "examples_zh", "examples_en")
    for k in required:
        if not meta.get(k):
            bad(f"缺字段 {k}")
        else:
            ok(k)
    if meta.get("type") != "mcp":
        bad("type must be mcp")
    else:
        ok("type=mcp")
    for k in ("examples_zh", "examples_en"):
        v = meta.get(k) or []
        if not (2 <= len(v) <= 5):
            bad(f"{k} 条数 {len(v)}，官方口径 2–5 条")
        elif any(len(str(x)) < 4 for x in v):
            bad(f"{k} 有过短示例")
        else:
            ok(f"{k} {len(v)} 条")


def check_mcp(offline: bool) -> None:
    print("[3/4] MCP transport and standalone Python helper")
    mcp = load("mcp.json")
    expected = {"mcpServers": {"respire": {
        "type": "streamableHttp", "url": "http://127.0.0.1:15169/mcp",
        "headers": {"Authorization": "Bearer ${RSRS_RPC_TOKEN}"}}}}
    if mcp != expected:
        bad("mcp.json must use streamableHttp with explicit Bearer authentication and no preAuth")
    else:
        ok("direct Runtime /mcp; no CLI transport or pre-auth")
    helper = os.path.join(SRC, "..", "plugins", "respire", "hooks", "connector_auth.py")
    for name in ("connector_auth.py", "respire_runtime.py"):
        path = os.path.join(os.path.dirname(helper), name)
        if not os.path.isfile(path):
            bad("missing " + name)
        else:
            with open(path, encoding="utf-8") as source:
                compile(source.read(), path, "exec")
            ok(name + " compiles")
    if offline:
        print("  - offline: live account probe not performed")
        return
    for action, pattern in (("--version", r"respire-runtime-auth\s+(\d+\.\d+\.\d+)"),
                            ("status", r"User\s+PASS")):
        try:
            result = subprocess.run([sys.executable, helper, action], capture_output=True,
                                    text=True, encoding="utf-8", timeout=10)
            if result.returncode or not re.search(pattern, result.stdout):
                bad(action + ": " + (result.stderr.strip() or result.stdout.strip()))
            else:
                ok(action + " matches the connector contract")
        except subprocess.TimeoutExpired:
            bad(action + " exceeded 10 seconds")

def check_zip() -> None:
    print("[4/4] package contents")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in ("connector-meta.json", "mcp.json", "icon.svg"):
            archive.write(os.path.join(SRC, rel), rel)
        for name in ("connector_auth.py", "respire_runtime.py"):
            archive.write(os.path.join(SRC, "..", "plugins", "respire", "hooks", name), "hooks/" + name)
        for root, _dirs, files in os.walk(os.path.join(SRC, "skills")):
            for name in files:
                path = os.path.join(root, name)
                archive.write(path, os.path.relpath(path, SRC))
    with zipfile.ZipFile(buffer) as archive:
        required = {"connector-meta.json", "mcp.json", "icon.svg",
                    "hooks/connector_auth.py", "hooks/respire_runtime.py",
                    "skills/respire-memory/SKILL.md"}
        if set(archive.namelist()) == required:
            ok("flat connector package includes MCP, auth helper and Runtime client")
        else:
            bad("incorrect connector archive contents")

def main() -> int:
    offline = "--offline" in sys.argv
    print(f"自检目录：{SRC}\n")
    meta = load("connector-meta.json")
    check_layout()
    check_meta(meta)
    check_mcp(offline)
    check_zip()
    print()
    if fail:
        print(f"RESULT: FAIL（{len(fail)} 项不过，{ok_n} 项通过）")
        for f in fail:
            print(f"  - {f}")
        return 1
    print(f"RESULT: PASS（{ok_n} 项通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
