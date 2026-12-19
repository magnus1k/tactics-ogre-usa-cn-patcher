#!/usr/bin/env python3
"""Graphical frontend for Tactics Ogre (USA / ULUS-10565) Chinese Localization Patcher.

Zero third-party dependencies (uses Python built-in tkinter + ttk) and directly reuses
patch_iso.build_patched_iso().
"""

from __future__ import annotations

import ctypes
import queue
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

import patch_iso
import patch_ov

APP_TITLE = "皇家骑士团：命运之轮 (美版 / One Vision v1.11d) 汉化补丁合成工具"
STEP_RE = re.compile(r"\[(\d+)/9\]")
DEFAULT_OUT_VANILLA = "Tactics_Ogre_USA_CN.iso"
DEFAULT_OUT_OV = "Tactics_Ogre_USA_OneVision_v1.11d_CN.iso"


def enable_windows_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


class QueueWriter:
    def __init__(self, msg_queue: queue.Queue[tuple[str, str]]) -> None:
        self.q = msg_queue

    def write(self, text: str) -> int:
        if text:
            self.q.put(("log", text))
        return len(text)

    def flush(self) -> None:
        pass


class PatcherApp(ttk.Frame):
    def __init__(self, master: tk.Tk) -> None:
        super().__init__(master, padding=14)
        self.master = master
        self.pack(fill="both", expand=True)

        self.mode_var = tk.StringVar(value="vanilla")
        self.usa_label_var = tk.StringVar()
        self.sub_var = tk.StringVar()
        self.usa_var = tk.StringVar()
        self.wgf_var = tk.StringVar()
        self.eboot_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.status_var = tk.StringVar(value="请选择目标 ISO 和 WGF 汉化版 ISO。")

        self.msg_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.is_running = False

        self._build_ui()
        self._on_mode_change()
        self._autodetect_local_eboot()
        self.after(80, self._poll_queue)

    def _build_ui(self) -> None:
        self.columnconfigure(1, weight=1)

        header = ttk.Label(
            self,
            text="Tactics Ogre (美版 / One Vision v1.11d) 中文汉化合成器",
            font=("Microsoft YaHei UI", 13, "bold"),
        )
        header.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

        sub = ttk.Label(
            self,
            textvariable=self.sub_var,
            foreground="#555555",
            wraplength=680,
        )
        sub.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 10))

        # Target version selector
        mode_frame = ttk.Frame(self)
        mode_frame.grid(row=2, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(mode_frame, text="目标版本：").pack(side="left", padx=(0, 8))
        self.rb_vanilla = ttk.Radiobutton(
            mode_frame,
            text="原版美版 (Vanilla USA)",
            variable=self.mode_var,
            value="vanilla",
            command=self._on_mode_change,
        )
        self.rb_vanilla.pack(side="left", padx=(0, 16))
        self.rb_ov = ttk.Radiobutton(
            mode_frame,
            text="One Vision v1.11d 改版",
            variable=self.mode_var,
            value="ov",
            command=self._on_mode_change,
        )
        self.rb_ov.pack(side="left")

        self._add_file_row(3, self.usa_label_var, self.usa_var, self._pick_usa)
        self._add_file_row(4, "WGF 汉化 ISO (ULJM-05753)：", self.wgf_var, self._pick_wgf)
        self._add_file_row(5, "解密版 EBOOT (可选)：", self.eboot_var, self._pick_eboot)
        self._add_file_row(6, "输出汉化 ISO 路径：", self.out_var, self._pick_out)

        hint = ttk.Label(
            self,
            text="提示：若源 ISO 的 EBOOT 为官方加密版，请在 PPSSPP「工具 → 开发者工具」勾选「转储解密后的 EBOOT.BIN」，启动一次后选择导出的 ULUS10565.BIN。",
            foreground="#666666",
            wraplength=680,
        )
        hint.grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 10))

        # Action bar
        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(0, 10))
        btn_frame.columnconfigure(2, weight=1)

        self.start_btn = ttk.Button(btn_frame, text="开始合成汉化 ISO", command=self._start_patch)
        self.start_btn.grid(row=0, column=0, padx=(0, 8), ipadx=12, ipady=4)

        self.compat_btn = ttk.Button(
            btn_frame, text="一键配置 PPSSPP compat.ini", command=self._configure_compat_ini
        )
        self.compat_btn.grid(row=0, column=1, padx=(0, 8), ipadx=8, ipady=4)

        self.help_btn = ttk.Button(btn_frame, text="EBOOT 导出说明", command=self._show_eboot_help)
        self.help_btn.grid(row=0, column=3, ipadx=6, ipady=4)

        # Progress bar & status
        self.progress = ttk.Progressbar(self, orient="horizontal", mode="determinate", maximum=10)
        self.progress.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(0, 4))

        status_lbl = ttk.Label(self, textvariable=self.status_var)
        status_lbl.grid(row=10, column=0, columnspan=3, sticky="w", pady=(0, 6))

        # Live log box
        self.log_box = scrolledtext.ScrolledText(
            self, height=14, state="disabled", font=("Consolas", 9), wrap="word"
        )
        self.log_box.grid(row=11, column=0, columnspan=3, sticky="nsew")
        self.rowconfigure(11, weight=1)

    def _add_file_row(self, row: int, label: str | tk.StringVar, var: tk.StringVar, cmd) -> None:
        if isinstance(label, tk.StringVar):
            ttk.Label(self, textvariable=label, width=26).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        else:
            ttk.Label(self, text=label, width=26).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        entry = ttk.Entry(self, textvariable=var)
        entry.grid(row=row, column=1, sticky="ew", pady=4, padx=(0, 8))
        ttk.Button(self, text="浏览...", command=cmd, width=9).grid(row=row, column=2, pady=4)

    def _on_mode_change(self) -> None:
        is_ov = self.mode_var.get() == "ov"
        if is_ov:
            self.usa_label_var.set("One Vision v1.11d ISO：")
            self.sub_var.set(
                "100% 保留 One Vision v1.11d 全部机制/平衡改动，集成 2,897 条 OV 专属汉化与 216 字动态扩展字库。"
            )
            self.status_var.set("请选择 One Vision v1.11d ISO 和 WGF 汉化版 ISO。")
        else:
            self.usa_label_var.set("美版原版 ISO (ULUS-10565)：")
            self.sub_var.set(
                "无损迁移 WGF 字库、全剧情、菜单、沃伦报告、塔罗牌问答与片头中文字幕，100% 保留美版数值。"
            )
            self.status_var.set("请选择美版原版 ISO 和 WGF 汉化版 ISO。")

        cur_out = self.out_var.get().strip()
        if cur_out:
            p = Path(cur_out)
            if is_ov and p.name == DEFAULT_OUT_VANILLA:
                self.out_var.set(str(p.with_name(DEFAULT_OUT_OV)))
            elif not is_ov and p.name == DEFAULT_OUT_OV:
                self.out_var.set(str(p.with_name(DEFAULT_OUT_VANILLA)))

    def _autodetect_local_eboot(self) -> None:
        base_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        for cand in (Path.cwd() / "ULUS10565.BIN", base_dir / "ULUS10565.BIN"):
            if cand.is_file():
                self.eboot_var.set(str(cand))
                self._append_log(f"[自动检测] 已发现解密版 EBOOT: {cand}\n")
                break

    def _pick_usa(self) -> None:
        is_ov = self.mode_var.get() == "ov"
        title = "选择 One Vision v1.11d ISO" if is_ov else "选择美版原版 ISO (ULUS-10565)"
        path = filedialog.askopenfilename(
            title=title,
            filetypes=[("PSP ISO 镜像", "*.iso *.ISO"), ("所有文件", "*.*")],
        )
        if path:
            self.usa_var.set(path)
            if not self.out_var.get().strip():
                p = Path(path)
                self.out_var.set(str(p.with_name(DEFAULT_OUT_OV if is_ov else DEFAULT_OUT_VANILLA)))
            if not self.eboot_var.get().strip():
                cand = Path(path).parent / "ULUS10565.BIN"
                if cand.is_file():
                    self.eboot_var.set(str(cand))

    def _pick_wgf(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 WGF 汉化版 ISO (ULJM-05753)",
            filetypes=[("PSP ISO 镜像", "*.iso *.ISO"), ("所有文件", "*.*")],
        )
        if path:
            self.wgf_var.set(path)

    def _pick_eboot(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 PPSSPP 导出的解密版 EBOOT (ULUS10565.BIN)",
            filetypes=[("PSP ELF / BIN", "*.bin *.BIN *.elf"), ("所有文件", "*.*")],
        )
        if path:
            self.eboot_var.set(path)

    def _pick_out(self) -> None:
        is_ov = self.mode_var.get() == "ov"
        path = filedialog.asksaveasfilename(
            title="选择输出汉化 ISO 保存路径",
            defaultextension=".iso",
            initialfile=DEFAULT_OUT_OV if is_ov else DEFAULT_OUT_VANILLA,
            filetypes=[("PSP ISO 镜像", "*.iso")],
        )
        if path:
            self.out_var.set(path)

    def _append_log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

        m = STEP_RE.search(text)
        if m:
            step = int(m.group(1))
            self.progress["value"] = step
            self.status_var.set(f"正在处理阶段 [{step}/9]...")
        elif "[Verify]" in text:
            self.progress["value"] = 9.5
            self.status_var.set("正在进行 SHA-256 逐文件回读校验...")

    def _set_running(self, running: bool) -> None:
        self.is_running = running
        state = "disabled" if running else "normal"
        self.start_btn.configure(state=state)
        self.compat_btn.configure(state=state)
        self.rb_vanilla.configure(state=state)
        self.rb_ov.configure(state=state)

    def _start_patch(self) -> None:
        if self.is_running:
            return
        usa = self.usa_var.get().strip()
        wgf = self.wgf_var.get().strip()
        out = self.out_var.get().strip()
        eboot = self.eboot_var.get().strip()

        if not usa or not Path(usa).is_file():
            need = "One Vision v1.11d ISO" if self.mode_var.get() == "ov" else "美版原版 ISO (ULUS-10565)"
            messagebox.showwarning("缺少文件", f"请先选择有效的 {need}。")
            return
        if not wgf or not Path(wgf).is_file():
            messagebox.showwarning("缺少文件", "请先选择有效的 WGF 汉化版 ISO (ULJM-05753)。")
            return
        if not out:
            messagebox.showwarning("缺少路径", "请指定输出 ISO 保存路径。")
            return
        out_path = Path(out)
        if out_path.exists():
            if not messagebox.askyesno("覆盖确认", f"输出文件已存在：\n{out_path}\n\n是否覆盖？"):
                return
            try:
                out_path.unlink()
            except OSError as exc:
                messagebox.showerror("无法删除旧文件", f"无法覆盖已有文件（可能正被 PPSSPP 占用）：\n{exc}")
                return

        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress["value"] = 0
        self.status_var.set("正在校验源 ISO 并开始合成...")
        self._set_running(True)

        eboot_path = Path(eboot) if eboot else None
        mode = self.mode_var.get()
        worker = threading.Thread(
            target=self._run_worker,
            args=(mode, Path(usa), Path(wgf), out_path, eboot_path),
            daemon=True,
        )
        worker.start()

    def _run_worker(self, mode: str, usa: Path, wgf: Path, out: Path, eboot: Path | None) -> None:
        writer = QueueWriter(self.msg_queue)
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = writer  # type: ignore[assignment]
        sys.stderr = writer  # type: ignore[assignment]
        try:
            if mode == "ov":
                patch_ov.build_ov_patched_iso(usa, wgf, out, eboot)
            else:
                patch_iso.build_patched_iso(usa, wgf, out, eboot)
            self.msg_queue.put(("done", str(out)))
        except Exception as exc:
            self.msg_queue.put(("error", str(exc)))
        finally:
            sys.stdout = old_out
            sys.stderr = old_err

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "done":
                    self.progress["value"] = 10
                    self.status_var.set("合成与 SHA-256 校验全部通过！")
                    self._set_running(False)
                    messagebox.showinfo(
                        "合成成功",
                        f"汉化版 ISO 已生成并通过全部 22 个文件的 SHA-256 校验：\n{payload}\n\n"
                        "如在 PPSSPP 中游玩，请点击「一键配置 PPSSPP compat.ini」启用多页字库兼容。",
                    )
                elif kind == "error":
                    self.status_var.set("合成失败，请查看下方日志。")
                    self._append_log(f"\n[错误] {payload}\n")
                    self._set_running(False)
                    messagebox.showerror("合成失败", payload)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    def _configure_compat_ini(self) -> None:
        folder = filedialog.askdirectory(title="选择 PPSSPP 安装根目录（包含 memstick 或 assets 文件夹）")
        if not folder:
            return
        root = Path(folder)
        target = root / "memstick" / "PSP" / "SYSTEM" / "compat.ini"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            content = target.read_text(encoding="utf-8") if target.exists() else ""
            if re.search(r"^\s*ULUS10565\s*=\s*true\b", content, re.IGNORECASE | re.MULTILINE):
                messagebox.showinfo("已配置", f"{target}\n中已包含 ULUS10565 = true，无需重复写入。")
                return

            if "[FakeMipmapChange]" in content:
                updated = content.replace(
                    "[FakeMipmapChange]",
                    "[FakeMipmapChange]\nULUS10565 = true",
                    1,
                )
            else:
                sep = "\n\n" if content and not content.endswith("\n\n") else ""
                updated = content + sep + "[FakeMipmapChange]\nULUS10565 = true\n"

            target.write_text(updated, encoding="utf-8")
            self._append_log(f"[PPSSPP] 已写入多页字库兼容配置 -> {target}\n")
            messagebox.showinfo(
                "配置完成",
                f"已成功写入：\n{target}\n\n请重启 PPSSPP 使配置生效。",
            )
        except Exception as exc:
            messagebox.showerror("写入失败", f"无法写入 compat.ini：\n{exc}")

    def _show_eboot_help(self) -> None:
        messagebox.showinfo(
            "如何导出解密版美版 EBOOT.BIN",
            "原版美版 ISO 中的 EBOOT.BIN 为索尼官方加密格式 (~PSP)，\n"
            "工具需读取解密版 EBOOT 以打入中文自动折行与 1.5 MB 字体池补丁：\n\n"
            "1. 打开 PPSSPP → 游戏设置 → 工具 → 开发者工具\n"
            "2. 勾选「转储解密后的 EBOOT.BIN」\n"
            "3. 启动一次原版美版 ISO，进到标题画面后关闭游戏\n"
            "4. 在 PPSSPP\\memstick\\PSP\\SYSTEM\\DUMP\\ 找到 ULUS10565.BIN\n"
            "5. 在本界面「解密版 EBOOT」栏选中该文件（或直接放到本工具同目录）",
        )


def main() -> None:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    root.title(APP_TITLE)
    root.geometry("740x580")
    root.minsize(660, 520)
    try:
        ttk.Style().theme_use("vista")
    except Exception:
        pass
    PatcherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
