# -*- coding: utf-8 -*-
"""路线库图形管理工具（本地维护者用，不内置 GitHub token）。

双击 tools\路线管理.bat 启动。
"""
from __future__ import annotations

import json
import os
import re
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
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        p = subprocess.run(
            [python_exe(), str(CLI), *args], cwd=str(ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env,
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
        root.geometry("1200x760")
        root.minsize(900, 560)
        try:
            root.option_add("*Font", ("Microsoft YaHei UI", 10))
        except tk.TclError:
            pass

        titlebar = ttk.Frame(root, padding=(14, 12, 14, 0))
        titlebar.pack(fill="x")
        ttk.Label(titlebar, text="路线库管理",
                  font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        ttk.Label(titlebar, text="选择路线 → 新增/批量上传 → 检查 → 推送 GitHub。删除/下架都需要再推送才会同步到 GitHub。",
                  foreground="#666").pack(anchor="w", pady=(2, 0))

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

        content = ttk.PanedWindow(body, orient="horizontal")
        tree_frame = ttk.Frame(content)
        self.tree = ttk.Treeview(
            tree_frame, show="tree headings",
            columns=("id", "name", "seed", "status", "notes"),
            height=18,
        )
        self.tree.heading("#0", text="宝可梦 / 图鉴")
        self.tree.heading("id", text="路线 ID")
        self.tree.heading("name", text="路线名")
        self.tree.heading("seed", text="seed")
        self.tree.heading("status", text="状态")
        self.tree.heading("notes", text="备注")
        self.tree.column("#0", width=230, minwidth=180)
        self.tree.column("id", width=145, minwidth=100)
        self.tree.column("name", width=170, minwidth=110)
        self.tree.column("seed", width=170, minwidth=120)
        self.tree.column("status", width=65, minwidth=55)
        self.tree.column("notes", width=240, minwidth=140)
        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.tree.tag_configure("species", font=("Microsoft YaHei UI", 10, "bold"))
        self.tree.tag_configure("route", font=("Microsoft YaHei UI", 10))
        self.tree.tag_configure("retired", foreground="#999999")
        content.add(tree_frame, weight=4)

        detail = ttk.Frame(content, padding=(14, 4, 4, 4))
        self.d_name = tk.StringVar(value="未选择路线")
        self.d_id = tk.StringVar(value="—")
        self.d_seed = tk.StringVar(value="—")
        self.d_status = tk.StringVar(value="—")
        self.d_file = tk.StringVar(value="—")
        ttk.Label(detail, textvariable=self.d_name,
                  font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
        ttk.Label(detail, textvariable=self.d_id, foreground="#777").pack(anchor="w", pady=(2, 10))
        for label, var in (("seed", self.d_seed), ("状态", self.d_status)):
            row = ttk.Frame(detail)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label, width=6, foreground="#777").pack(side="left")
            ttk.Label(row, textvariable=var).pack(side="left", fill="x", expand=True)
        ttk.Label(detail, text="备注", foreground="#777").pack(anchor="w", pady=(8, 2))
        self.d_notes = tk.Text(detail, height=7, wrap="word", state="disabled",
                               background="#f7f8fa", relief="flat")
        self.d_notes.pack(fill="both", expand=True)
        ttk.Label(detail, text="路线文件", foreground="#777").pack(anchor="w", pady=(8, 2))
        ttk.Label(detail, textvariable=self.d_file, wraplength=300, foreground="#555").pack(anchor="w")
        dacts = ttk.Frame(detail)
        dacts.pack(fill="x", pady=(10, 0))
        ttk.Button(dacts, text="打开路线文件", command=self.open_route_file).pack(side="left")
        ttk.Button(dacts, text="打开所在文件夹", command=self.open_route_dir).pack(side="left", padx=(6, 0))
        ttk.Label(detail, text="提示：下架只标记 active=false；删除会真正移除文件。\n两者都要点「推送 GitHub」才会同步。",
                  foreground="#8A6D1D", wraplength=300).pack(anchor="w", pady=(12, 0))
        content.add(detail, weight=2)
        body.add(content, weight=4)

        log_frame = ttk.LabelFrame(body, text="操作输出", padding=6)
        self.log = tk.Text(log_frame, height=8, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True)
        body.add(log_frame, weight=1)

        self._route = None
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
            parent = self.tree.insert("", "end", text=f"#{species}  {name}  ({len(rows)} 条)",
                                      open=True, tags=("species",))
            for row in rows:
                rid = str(row.get("route_id") or "")
                active = row.get("active", True) is not False
                iid = f"r:{rid}"
                self.tree.insert(
                    parent, "end", iid=iid, text="",
                    values=(rid, row.get("name") or "", row.get("seed") or "随机",
                            "启用" if active else "下架", row.get("notes") or ""),
                    tags=("route",) if active else ("route", "retired"),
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
        self._route = row
        if not row:
            return
        self.d_name.set(f"{row.get('boss') or row.get('name') or '路线'} · {row.get('name') or ''}".strip(" ·"))
        self.d_id.set(f"route_id：{row.get('route_id') or '—'}")
        self.d_seed.set(row.get("seed") or "随机")
        self.d_status.set("启用" if row.get("active", True) is not False else "已下架")
        self.d_file.set(str(row.get("file") or "—"))
        self.d_notes.configure(state="normal")
        self.d_notes.delete("1.0", "end")
        self.d_notes.insert("1.0", str(row.get("notes") or "（无）"))
        self.d_notes.configure(state="disabled")
        self.log_write(f"已选中 {row.get('route_id')} · {row.get('name') or ''}")

    def open_route_file(self) -> None:
        row = self._route
        if not row:
            return
        path = ROUTES / str(row.get("file") or "")
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打开失败", str(exc))

    def open_route_dir(self) -> None:
        row = self._route
        if not row:
            return
        path = ROUTES / str(row.get("file") or "")
        try:
            os.startfile(str(path.parent))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打开失败", str(exc))

    def add_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        dlg.title("新增 / 批量上传路线")
        # 先按屏幕给一个足够大的尺寸；Windows 下再最大化，避免高分屏缩放后内容被截断。
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        dlg.geometry(f"{min(900, max(700, sw - 120))}x{min(840, max(620, sh - 100))}")
        dlg.minsize(680, 600)
        dlg.resizable(True, True)
        def _maximize():
            try:
                dlg.state("zoomed")
            except tk.TclError:
                pass
        dlg.after(30, _maximize)
        dlg.transient(self.root)
        dlg.grab_set()

        # 内容较多，放进可滚动区域，避免小屏/缩放时被截断
        shell = ttk.Frame(dlg)
        shell.pack(fill="both", expand=True)
        canvas = tk.Canvas(shell, highlightthickness=0)
        ysb = ttk.Scrollbar(shell, orient="vertical", command=canvas.yview)
        frm = ttk.Frame(canvas, padding=16)
        win = canvas.create_window((0, 0), window=frm, anchor="nw")
        canvas.configure(yscrollcommand=ysb.set)
        canvas.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        frm.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))

        vars = {k: tk.StringVar() for k in ("file", "id", "name", "author")}
        vars["author"].set("JunLi")
        replace = tk.BooleanVar(value=False)
        selected: list[str] = []

        ttk.Label(frm, text="路线来源：程序「导出方案」得到的 JSON，或手写的路线 JSON。支持一次选多个。",
                  foreground="#555").pack(anchor="w", pady=(0, 2))
        ttk.Label(frm, text="上传时自动去掉：已刷次数、闪光统计、手动闪光标记、私人更新时间和旧版 ball_right。",
                  foreground="#8A6D1D", wraplength=700).pack(anchor="w", pady=(0, 6))

        def row(label: str, key: str, browse=False, hint: str = ""):
            ttk.Label(frm, text=label).pack(anchor="w", pady=(8, 2))
            box = ttk.Frame(frm)
            box.pack(fill="x")
            ttk.Entry(box, textvariable=vars[key]).pack(side="left", fill="x", expand=True)
            if browse:
                ttk.Button(box, text="选择多个…", command=browse_file).pack(side="left", padx=(6, 0))
            if hint:
                ttk.Label(frm, text=hint, foreground="#777", wraplength=700).pack(anchor="w", pady=(2, 0))

        def browse_file():
            paths = filedialog.askopenfilenames(
                parent=dlg, title="选择路线 JSON / 导出的方案 JSON（可多选）",
                filetypes=[("JSON", "*.json"), ("所有文件", "*.*")],
            )
            if not paths:
                return
            selected[:] = list(paths)
            vars["file"].set(str(paths[0]) if len(paths) == 1 else f"已选择 {len(paths)} 个文件")
            try:
                data = json.loads(Path(paths[0]).read_text(encoding="utf-8-sig"))
                if len(paths) == 1 and not vars["name"].get():
                    vars["name"].set(str(data.get("name") or ""))
                if len(paths) == 1 and not vars["id"].get():
                    vars["id"].set(str(data.get("route_id") or ""))
            except Exception:
                pass

        row("路线文件", "file", True, "单条：选 1 个；批量：一次选多个，下面会显示数量")
        row("路线 ID（可留空）", "id", hint="路线唯一标识，不是图鉴号。用于判断重复/更新；例如 kartana-01。批量时留空，自动生成。")
        row("路线显示名", "name", hint="给别人看的名字，例如「纸御剑 · 稳定路线」。批量时留空会使用文件自己的名字。")
        row("作者", "author", hint="默认 JunLi；可修改")
        ttk.Label(frm, text="备注").pack(anchor="w", pady=(8, 2))
        ttk.Label(frm, text="会随路线上传；批量时填写会应用到全部。", foreground="#777").pack(anchor="w", pady=(0, 2))
        notes = tk.Text(frm, height=5, wrap="word")
        notes.pack(fill="x", expand=False)
        ttk.Checkbutton(frm, text="route_id 已存在时替换（仅单条）", variable=replace).pack(anchor="w", pady=(8, 0))

        def next_id(path: str, used: set[str]) -> str:
            try:
                data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            except Exception:
                data = {}
            base = str(data.get("route_id") or "").strip()
            if not base:
                sp = int(data.get("species") or 0)
                nm = re.sub(r"[^0-9A-Za-z_-]+", "-", str(data.get("name") or "route")).strip("-").lower()
                base = f"sp{sp}-{nm[:28] or 'route'}"
            cand, n = base, 2
            while cand in used:
                cand = f"{base}-{n}"
                n += 1
            used.add(cand)
            return cand

        def do_one(path: str, rid: str, name: str, author: str, note: str, repl: bool) -> tuple[bool, str]:
            args = ["add", "--input", path, "--id", rid]
            if name:
                args += ["--name", name]
            if author:
                args += ["--author", author]
            if note:
                args += ["--notes", note]
            if repl:
                args.append("--replace")
            return run_cli(*args)

        def ok():
            files = list(selected) if selected else ([vars["file"].get().strip()] if vars["file"].get().strip() else [])
            if not files or not Path(files[0]).is_file():
                messagebox.showwarning("缺少文件", "请选择路线 JSON", parent=dlg)
                return
            if len(files) > 1:
                if replace.get():
                    messagebox.showinfo("批量模式", "批量上传不会替换已有路线，重复 ID 会自动加后缀。", parent=dlg)
                used = {str(x.get("route_id") or "") for x in load_index().get("routes", [])}
                failures = []
                for path in files:
                    rid = next_id(path, used)
                    good, out = do_one(path, rid, vars["name"].get().strip(),
                                       vars["author"].get().strip(),
                                       notes.get("1.0", "end").strip(), False)
                    self.log_write(out or f"{Path(path).name}: {'成功' if good else '失败'}")
                    if not good:
                        failures.append(f"{Path(path).name}: {out[:500]}")
                self.refresh()
                if failures:
                    messagebox.showerror("批量上传部分失败", "\n".join(failures[:8]), parent=dlg)
                else:
                    messagebox.showinfo("批量上传完成", f"已上传 {len(files)} 条路线", parent=dlg)
                    dlg.destroy()
                return
            path = files[0]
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
        ttk.Button(acts, text="保存 / 批量上传", command=ok).pack(side="right")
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
