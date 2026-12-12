# -*- coding: utf-8 -*-
"""路线库图形管理工具（本地维护者用，不内置 GitHub token）。

双击 tools\路线管理.bat 启动。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
ROUTES = ROOT / "routes"
CLI = TOOLS / "route_admin.py"


def python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        other = exe.with_name("python.exe")
        if other.is_file():
            return str(other)
    return str(exe)


def run_cli(*args: str) -> tuple[bool, str]:
    try:
        p = subprocess.run(
            [python_exe(), str(CLI), *args], cwd=str(ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, out


def load_index() -> dict:
    path = ROUTES / "index.json"
    if not path.is_file():
        return {"routes": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {"routes": []}
    except (OSError, ValueError):
        return {"routes": []}


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("路线库管理 · 极巨大冒险助手")
        root.geometry("1120x720")
        root.minsize(900, 560)
        try:
            root.option_add("*Font", ("Microsoft YaHei UI", 10))
        except tk.TclError:
            pass

        top = ttk.Frame(root, padding=(12, 10, 12, 4))
        top.pack(fill="x")
        ttk.Button(top, text="新增路线", command=self.add_dialog).pack(side="left")
        ttk.Button(top, text="删除选中", command=self.delete_selected).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="下架选中", command=self.archive_selected).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="刷新", command=self.refresh).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="推送 GitHub", command=self.push).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="打开 routes 目录", command=self.open_routes).pack(side="left", padx=(8, 0))
        self.status = tk.StringVar(value="就绪")
        ttk.Label(top, textvariable=self.status).pack(side="right")

        body = ttk.PanedWindow(root, orient="vertical")
        body.pack(fill="both", expand=True, padx=12, pady=(4, 12))

        tree_frame = ttk.Frame(body)
        self.tree = ttk.Treeview(
            tree_frame, show="tree headings",
            columns=("id", "name", "seed", "status", "notes"),
            height=18,
        )
        self.tree.heading("#0", text="宝可梦 / 路线")
        self.tree.heading("id", text="route_id")
        self.tree.heading("name", text="路线名")
        self.tree.heading("seed", text="seed")
        self.tree.heading("status", text="状态")
        self.tree.heading("notes", text="备注")
        self.tree.column("#0", width=250, minwidth=180)
        self.tree.column("id", width=150, minwidth=100)
        self.tree.column("name", width=180, minwidth=120)
        self.tree.column("seed", width=180, minwidth=120)
        self.tree.column("status", width=70, minwidth=55)
        self.tree.column("notes", width=260, minwidth=150)
        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        body.add(tree_frame, weight=3)

        log_frame = ttk.LabelFrame(body, text="输出 / 备注", padding=6)
        self.log = tk.Text(log_frame, height=10, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True)
        body.add(log_frame, weight=1)

        self.items: dict[str, dict] = {}
        self.tree.bind("<<TreeviewSelect>>", self.show_selected)
        self.refresh()

    def log_write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.items.clear()
        data = load_index()
        groups: dict[int, list[dict]] = {}
        for row in data.get("routes") or []:
            if isinstance(row, dict):
                groups.setdefault(int(row.get("species") or 0), []).append(row)
        total = 0
        for species in sorted(groups):
            rows = groups[species]
            name = rows[0].get("boss") or rows[0].get("name") or f"#{species}"
            parent = self.tree.insert("", "end", text=f"#{species} {name}  ({len(rows)} 条)", open=True)
            for row in rows:
                rid = str(row.get("route_id") or "")
                active = row.get("active", True) is not False
                iid = f"r:{rid}"
                self.tree.insert(
                    parent, "end", iid=iid,
                    text="  " + ("●" if active else "○"),
                    values=(rid, row.get("name") or "", row.get("seed") or "随机",
                            "启用" if active else "下架", row.get("notes") or ""),
                )
                self.items[iid] = row
                total += 1
        self.status.set(f"共 {total} 条路线 · {len(groups)} 只宝可梦")
        self.log_write(f"已刷新：{total} 条路线")

    def selected(self) -> dict | None:
        sel = self.tree.selection()
        if not sel:
            return None
        return self.items.get(sel[0])

    def show_selected(self, _event=None) -> None:
        row = self.selected()
        if not row:
            return
        self.log_write(
            f"route_id: {row.get('route_id')}\n"
            f"宝可梦: #{row.get('species')} {row.get('boss') or row.get('name') or ''}\n"
            f"seed: {row.get('seed') or '随机'}\n"
            f"文件: {row.get('file')}\n"
            f"备注: {row.get('notes') or '（无）'}"
        )

    def add_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("新增 / 替换路线")
        dlg.geometry("620x420")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=14)
        frm.pack(fill="both", expand=True)
        vars = {k: tk.StringVar() for k in ("file", "id", "name", "author")}
        replace = tk.BooleanVar(value=False)

        ttk.Label(frm, text="路线来源：程序「导出方案」得到的 JSON，或手写的路线 JSON。",
                  foreground="#555").pack(anchor="w", pady=(0, 2))
        ttk.Label(frm, text="上传时自动去掉：已刷次数、闪光统计、手动闪光标记、私人更新时间和旧版 ball_right。",
                  foreground="#8A6D1D", wraplength=560).pack(anchor="w", pady=(0, 6))

        def row(label: str, key: str, browse=False, hint: str = ""):
            ttk.Label(frm, text=label).pack(anchor="w", pady=(8, 2))
            box = ttk.Frame(frm)
            box.pack(fill="x")
            ttk.Entry(box, textvariable=vars[key]).pack(side="left", fill="x", expand=True)
            if browse:
                ttk.Button(box, text="选择…", command=lambda: browse_file(key)).pack(side="left", padx=(6, 0))
            if hint:
                ttk.Label(frm, text=hint, foreground="#777").pack(anchor="w", pady=(2, 0))

        def browse_file(key: str):
            p = filedialog.askopenfilename(
                parent=dlg, title="选择路线 JSON / 导出的方案 JSON",
                filetypes=[("JSON", "*.json"), ("所有文件", "*.*")],
            )
            if p:
                vars[key].set(p)
                try:
                    data = json.loads(Path(p).read_text(encoding="utf-8-sig"))
                    if not vars["name"].get():
                        vars["name"].set(str(data.get("name") or ""))
                    if not vars["id"].get():
                        vars["id"].set(str(data.get("route_id") or ""))
                except Exception:
                    pass

        row("路线文件", "file", True, "点「选择…」选一个 .json 文件")
        row("路线 ID（可留空）", "id", hint="英文/数字唯一标识，例如 zygarde-01；留空自动生成")
        row("路线显示名", "name", hint="显示在路线库里的名字，例如「基格尔德 · 稳定路线」")
        row("作者", "author", hint="例如 JunLi；可留空")
        ttk.Label(frm, text="备注").pack(anchor="w", pady=(8, 2))
        ttk.Label(frm, text="会随路线文件上传；下载后显示在路线详情里。", foreground="#777").pack(anchor="w", pady=(0, 2))
        notes = tk.Text(frm, height=6, wrap="word")
        notes.pack(fill="both", expand=True)
        ttk.Checkbutton(frm, text="route_id 已存在时替换", variable=replace).pack(anchor="w", pady=(8, 0))

        def ok():
            path = vars["file"].get().strip()
            if not path:
                messagebox.showwarning("缺少文件", "请选择路线 JSON", parent=dlg)
                return
            args = ["add", "--input", path]
            if vars["id"].get().strip():
                args += ["--id", vars["id"].get().strip()]
            if vars["name"].get().strip():
                args += ["--name", vars["name"].get().strip()]
            if vars["author"].get().strip():
                args += ["--author", vars["author"].get().strip()]
            if notes.get("1.0", "end").strip():
                args += ["--notes", notes.get("1.0", "end").strip()]
            if replace.get():
                args.append("--replace")
            good, out = run_cli(*args)
            self.log_write(out)
            if good:
                dlg.destroy()
                self.refresh()
            else:
                messagebox.showerror("保存失败", out or "未知错误", parent=dlg)

        acts = ttk.Frame(frm)
        acts.pack(fill="x", pady=(12, 0))
        ttk.Button(acts, text="保存", command=ok).pack(side="right")
        ttk.Button(acts, text="取消", command=dlg.destroy).pack(side="right", padx=(0, 8))

    def delete_selected(self) -> None:
        row = self.selected()
        if not row:
            messagebox.showinfo("未选择", "请先选中一条路线")
            return
        rid = str(row.get("route_id") or "")
        if not messagebox.askyesno("删除路线", f"确定删除 {rid}？\n文件也会删除。"):
            return
        good, out = run_cli("delete", "--id", rid)
        self.log_write(out)
        if not good:
            messagebox.showerror("删除失败", out)
        self.refresh()

    def archive_selected(self) -> None:
        row = self.selected()
        if not row:
            messagebox.showinfo("未选择", "请先选中一条路线")
            return
        rid = str(row.get("route_id") or "")
        if not messagebox.askyesno("下架路线", f"只下架 {rid}，文件保留？"):
            return
        good, out = run_cli("delete", "--id", rid, "--archive")
        self.log_write(out)
        if not good:
            messagebox.showerror("下架失败", out)
        self.refresh()

    def push(self) -> None:
        if not messagebox.askyesno("推送 GitHub", "将提交并推送 routes/ 到 origin/main，继续？"):
            return
        good, out = run_cli("push", "-m", "Update route library")
        self.log_write(out)
        if not good:
            messagebox.showerror("推送失败", out or "请检查 git 凭据/网络")

    def open_routes(self) -> None:
        ROUTES.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(ROUTES))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打开失败", str(exc))


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
