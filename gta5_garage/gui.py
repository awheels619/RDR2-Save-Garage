"""Tkinter desktop window for GTA V Save Garage (Xbox Series X|S).

Made by DeepSeek & awheels619.
"""
from __future__ import annotations

import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from . import __version__, cli, gta5save

BG = "#f3efe7"
CARD = "#fbf9f4"
ACCENT = "#2e6b4f"
ACCENT_DARK = "#23523c"
TEXT = "#2a2622"
MUTED = "#7a7166"
WARN = "#8c2f24"

STEPS = [
    ("Sign in", "Connect the Xbox app"),
    ("Get saves", "Pick a GTA V cloud save"),
    ("Edit", "Cash and skills for Michael, Franklin, Trevor"),
    ("Send back", "Encrypt, upload and verify"),
]


def fmt_money(value):
    return gta5save.format_money(value)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("GTA V Save Garage - by DeepSeek & awheels619")
        self.geometry("1080x840")
        self.minsize(940, 720)
        self.configure(bg=BG)
        self.session = None
        self.signin_info = None
        self.entries: list[dict] = []
        self.current: dict | None = None
        self.raw_data: bytes | None = None
        self.raw_header: bytes | None = None
        self.pending_data: bytes | None = None
        self.pending_header: bytes | None = None
        self.pending_changes: list[dict] = []
        self.vars: dict[str, dict] = {}
        self._job_lock = threading.Lock()
        self._job_running = False
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD, relief="flat")
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=CARD, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 21, "bold"))
        style.configure("Step.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Accent.TButton", background=ACCENT, foreground="white", borderwidth=0,
                        padding=(16, 8), font=("Segoe UI", 10, "bold"))
        style.map("Accent.TButton", background=[("active", ACCENT_DARK), ("disabled", "#b7b0a4")])
        style.configure("Soft.TButton", background="#e7ded0", foreground=TEXT, borderwidth=0,
                        padding=(12, 7), font=("Segoe UI", 9))
        style.map("Soft.TButton", background=[("active", "#dbcfbc")])
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                        rowheight=30, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 8), font=("Segoe UI", 10))

        self._build_header()
        self.content = ttk.Frame(self)
        self.content.pack(fill="both", expand=True, padx=26, pady=(4, 8))
        self.pages = [ttk.Frame(self.content) for _ in STEPS]
        for p in self.pages:
            p.grid(row=0, column=0, sticky="nsew")
        self.content.rowconfigure(0, weight=1)
        self.content.columnconfigure(0, weight=1)
        self._build_page0()
        self._build_page1()
        self._build_page2()
        self._build_page3()
        self._build_log()
        self.goto(0)

    # ---- layout ----------------------------------------------------------
    def _build_header(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=26, pady=(18, 6))
        ttk.Label(top, text="GTA V Save Garage", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="Xbox Series X|S  ·  made by DeepSeek and awheels619",
                  style="Step.TLabel").pack(side="left", padx=(14, 0), pady=(10, 0))
        self.step_lbl = ttk.Label(top, text="", style="Step.TLabel")
        self.step_lbl.pack(side="right", pady=(10, 0))

    def _build_log(self):
        wrap = ttk.Frame(self)
        wrap.pack(fill="x", padx=26, pady=(0, 14))
        self.log_txt = tk.Text(wrap, height=5, bg="#201f1c", fg="#e8e2d6", insertbackground="white",
                              relief="flat", font=("Consolas", 9), wrap="word")
        self.log_txt.pack(fill="x")
        self.log_txt.configure(state="disabled")

    def _footer(self, page, back=None, next_text=None, next_cmd=None, extra=None):
        bar = ttk.Frame(page)
        bar.pack(fill="x", side="bottom", pady=(8, 0))
        if back is not None:
            ttk.Button(bar, text="Back", style="Soft.TButton", command=back).pack(side="left")
        if extra is not None:
            extra(bar)
        if next_text is not None:
            self._next_btn = ttk.Button(bar, text=next_text, style="Accent.TButton", command=next_cmd)
            self._next_btn.pack(side="right")

    def goto(self, index: int):
        for i, p in enumerate(self.pages):
            if i == index:
                p.tkraise()
        name, sub = STEPS[index]
        self.step_lbl.configure(text="Step %d of %d  ·  %s — %s" % (index + 1, len(STEPS), name, sub))

    # ---- step 0: sign in ------------------------------------------------
    def _build_page0(self):
        page = self.pages[0]
        card = ttk.Frame(page, style="Card.TFrame", padding=26)
        card.pack(fill="x", pady=(14, 0))
        ttk.Label(card, text="Connect to your Xbox cloud saves", style="Card.TLabel",
                  font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(card, text="The Xbox app on this PC signs in. Your password is never read or stored.\n"
                             "GTA V story saves live in Xbox Connected Storage under your Xbox profile.",
                  style="Muted.TLabel").pack(anchor="w", pady=(6, 16))
        self.btn_signin = ttk.Button(card, text="Sign in through Xbox app", style="Accent.TButton",
                                     command=self.signin)
        self.btn_signin.pack(anchor="w")
        self.lbl_signin = ttk.Label(card, text="Not signed in yet.", style="Card.TLabel")
        self.lbl_signin.pack(anchor="w", pady=(16, 0))
        self.lbl_target = ttk.Label(card, text="", style="Muted.TLabel", justify="left")
        self.lbl_target.pack(anchor="w", pady=(6, 0))
        self._footer(page, next_text="Next: get saves",
                     next_cmd=lambda: self.goto(1) if self.signin_info else
                     messagebox.showinfo("GTA V Save Garage", "Sign in first."))

    def signin(self):
        self.btn_signin.configure(state="disabled", text="Signing in...")
        self.lbl_signin.configure(text="Waiting for the Xbox app...")

        def work():
            s = cli.Session(cli.default_data_dir())
            try:
                info = {"xuid": s.identity.xuid,
                        "gamertag": s.broker.state.get("gamertag"),
                        "title_id": s.target["title_id"], "scid": s.target["scid"],
                        "pfn": s.target["pfn"], "name": s.target.get("name")}
            finally:
                s.close()
            return info

        def done(info):
            self.signin_info = info
            self.btn_signin.configure(state="normal", text="Sign in again")
            self.lbl_signin.configure(
                text="Signed in as %s  (XUID %s)" % (info.get("gamertag") or "Xbox player", info["xuid"]))
            self.lbl_target.configure(
                text="Target: %s\nTitle ID %s  ·  SCID %s\n%s" % (
                    info.get("name"), info["title_id"], info["scid"], info["pfn"]))
            self.log("Signed in as %s (XUID %s)" % (info.get("gamertag") or "?", info["xuid"]))

        self.bg("Sign in", work, done, on_error=lambda: self.btn_signin.configure(
            state="normal", text="Sign in through Xbox app"))

    # ---- step 1: cloud saves --------------------------------------------
    def _build_page1(self):
        page = self.pages[1]
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(8, 6))
        ttk.Label(bar, text="Story saves in Xbox cloud storage", style="TLabel",
                  font=("Segoe UI", 13, "bold")).pack(side="left")
        ttk.Button(bar, text="Refresh", style="Soft.TButton", command=self.refresh_cloud).pack(side="right")
        ttk.Button(bar, text="Restore latest backup", style="Soft.TButton",
                   command=self.restore_latest).pack(side="right", padx=(0, 8))
        wrap = ttk.Frame(page, style="Card.TFrame", padding=10)
        wrap.pack(fill="both", expand=True)
        cols = ("slot", "title", "modified")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("slot", text="Slot")
        self.tree.heading("title", text="Save")
        self.tree.heading("modified", text="Cloud modified (UTC)")
        self.tree.column("slot", width=150, stretch=False)
        self.tree.column("title", width=600)
        self.tree.column("modified", width=220, stretch=False)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.download_selected())
        self.lbl_cloud = ttk.Label(page, text="", style="TLabel", foreground=MUTED)
        self.lbl_cloud.pack(anchor="w", pady=(6, 0))
        self._footer(page, back=lambda: self.goto(0),
                     next_text="Download selected save", next_cmd=self.download_selected,
                     extra=lambda b: ttk.Label(b, text="", style="TLabel"))

    def refresh_cloud(self):
        if not self.signin_info:
            messagebox.showinfo("GTA V Save Garage", "Sign in first.")
            return
        self.lbl_cloud.configure(text="Reading cloud saves...")

        def work():
            s = cli.Session(cli.default_data_dir())
            try:
                _, entries = cli.collect_cloud(s)
                return [e for e in entries if cli.is_story_container(e["container"].get("fileName"))]
            finally:
                s.close()

        def done(entries):
            self.entries = entries
            self.tree.delete(*self.tree.get_children())
            for i, e in enumerate(entries):
                c = e["container"]
                label = e.get("label") or c.get("displayName") or "(untitled save)"
                self.tree.insert("", "end", iid=str(i),
                                 values=(c.get("fileName"), label, c.get("clientFileTime") or "?"))
            self.lbl_cloud.configure(text="%d GTA V story save(s) found." % len(entries))
            self.log("Found %d story save(s) in the cloud." % len(entries))

        self.bg("Refresh cloud saves", work, done)

    def download_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("GTA V Save Garage", "Select a save slot first.")
            return
        entry = self.entries[int(sel[0])]
        filename = entry["container"]["fileName"]

        def work():
            s = cli.Session(cli.default_data_dir())
            try:
                manifest, resp = s.storage.manifest(filename)
                atoms = cli.storage.atoms_of(manifest)
                data_atom = next((a for a in atoms if a["name"] == "Save Game Data"), None)
                header_atom = next((a for a in atoms if a["name"] == "Save Game Header"), None)
                if data_atom is None or header_atom is None:
                    raise cli.ToolError("save container is missing its data or header atom")
                data = s.storage.download(data_atom["atom"])
                header = s.storage.download(header_atom["atom"])
                folder = cli.default_data_dir() / "downloads" / cli.safe_name(filename)
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "Save_Game_Data.bin").write_bytes(data)
                (folder / "Save_Game_Header.bin").write_bytes(header)
                parsed = gta5save.Gta5Save.from_atom(data)
                save, encrypted = parsed
                return {"data": data, "header": header, "save": save, "fileName": filename,
                        "folder": str(folder), "label": entry.get("label") or filename}
            finally:
                s.close()

        def done(res):
            self.current = res
            self.raw_data = res["data"]
            self.raw_header = res["header"]
            self.pending_data = None
            self.pending_header = None
            self.pending_changes = []
            self.lbl_cloud.configure(text="Downloaded %s to %s" % (res["fileName"], res["folder"]))
            self.log("Downloaded %s (%d bytes)" % (res["fileName"], len(res["data"])))
            self.show_edit_page(res)
            self.goto(2)

        self.bg("Download save", work, done)

    def restore_latest(self):
        backups = cli.list_backups(cli.default_data_dir())
        if not backups:
            messagebox.showinfo("GTA V Save Garage", "No upload backups found yet.")
            return
        latest = backups[0]
        if not messagebox.askyesno(
                "Restore latest backup",
                "Upload the newest backup back to Xbox cloud storage?\n\n"
                "%s\n%s / %s\n%d bytes" % (
                    latest["name"], latest["fileName"], latest["atom"], latest["bytes"])):
            return

        def work():
            s = cli.Session(cli.default_data_dir())
            try:
                return cli.restore_backup(s, latest["dir"], log=self.log)
            finally:
                s.close()

        def done(res):
            self.log("DONE: restored %s / %s" % (res["fileName"], res["atom"]))
            messagebox.showinfo("GTA V Save Garage",
                                "Restored backup.\n\n%s / %s\nBackup: %s" % (
                                    res["fileName"], res["atom"], res["backup"]))

        self.bg("Restore backup", work, done)

    # ---- step 2: edit ---------------------------------------------------
    def _build_page2(self):
        page = self.pages[2]
        self.lbl_save = ttk.Label(page, text="", style="TLabel", font=("Segoe UI", 13, "bold"))
        self.lbl_save.pack(anchor="w", pady=(8, 2))
        self.lbl_save_info = ttk.Label(page, text="", style="TLabel", foreground=MUTED)
        self.lbl_save_info.pack(anchor="w", pady=(0, 8))
        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, 6))
        ttk.Button(top, text="Max all three characters", style="Soft.TButton",
                   command=self.fill_max_all).pack(side="left")
        ttk.Label(top, text="Values marked unavailable in this save are left untouched.",
                  style="TLabel", foreground=MUTED).pack(side="left", padx=12)
        self.notebook = ttk.Notebook(page)
        self.notebook.pack(fill="both", expand=True)
        self.char_tabs = {}
        for name in gta5save.CHARACTERS:
            frame = ttk.Frame(self.notebook, style="Card.TFrame", padding=18)
            self.notebook.add(frame, text=name)
            self.char_tabs[name] = frame
            self._build_char_tab(name, frame)
        self._footer(page, back=lambda: self.goto(1),
                     next_text="Apply edits & encrypt", next_cmd=self.apply_edits)

    def _build_char_tab(self, name, frame):
        head = ttk.Label(frame, text="%s Clinton" % name if name == "Franklin" else
                         ("%s De Santa" % name if name == "Michael" else "%s Philips" % name),
                         style="Card.TLabel", font=("Segoe UI", 13, "bold"))
        head.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        cash_var = tk.StringVar()
        sk_vars = {}
        row = 1
        ttk.Label(frame, text="Cash ($)", style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=5)
        cash_entry = tk.Entry(frame, textvariable=cash_var, width=24, font=("Segoe UI", 10),
                              relief="solid", bd=1)
        cash_entry.grid(row=row, column=1, sticky="w", pady=5)
        self._cash_entry = getattr(self, "_cash_entry", {})
        self._cash_entry[name] = cash_entry
        row += 1
        for key, label, _suffix in gta5save.SKILLS:
            var = tk.StringVar()
            sk_vars[key] = var
            ttk.Label(frame, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4)
            e = tk.Entry(frame, textvariable=var, width=10, font=("Segoe UI", 10), relief="solid", bd=1)
            e.grid(row=row, column=1, sticky="w", pady=4)
            self._skill_entry = getattr(self, "_skill_entry", {})
            self._skill_entry[(name, key)] = e
            row += 1
        self.vars[name] = {"cash": cash_var, "skills": sk_vars}
        ttk.Button(frame, text="Max %s" % name, style="Soft.TButton",
                   command=lambda n=name: self.fill_max_character(n)).grid(
            row=row, column=0, sticky="w", pady=(14, 0))

    def show_edit_page(self, res):
        save: gta5save.Gta5Save = res["save"]
        self.lbl_save.configure(text=res["label"])
        self.lbl_save_info.configure(
            text="%s  ·  %d characters in save  ·  CHKS %s  ·  %s" % (
                res["fileName"],
                sum(1 for c in save.characters.values() if c["present"]),
                "valid" if save.checksum_ok else "INVALID",
                res["folder"]))
        summary = save.summary()
        for name in gta5save.CHARACTERS:
            present = summary["characters"][name]["present"]
            self.char_tabs[name].tkraise()
            focus = self.notebook.nametowidget(self.notebook.tabs()[gta5save.CHARACTERS.index(name)])
            self.vars[name]["cash"].set("" if summary["characters"][name]["cash"] is None
                                        else str(summary["characters"][name]["cash"]))
            for key, _label, _suffix in gta5save.SKILLS:
                val = summary["characters"][name]["skills"][key]["value"]
                self.vars[name]["skills"][key].set("" if val is None else str(val))
            state = "normal" if summary["characters"][name]["cash_editable"] else "disabled"
            self._cash_entry[name].configure(state=state)
            for key, _label, _suffix in gta5save.SKILLS:
                ed = summary["characters"][name]["skills"][key]["editable"]
                self._skill_entry[(name, key)].configure(state="normal" if ed else "disabled")
            self.notebook.tab(gta5save.CHARACTERS.index(name),
                              text=name if present else name + " (not in save)")

    def fill_max_character(self, name):
        save = self.current["save"]
        info = save.characters.get(name)
        if not info or not info["present"]:
            return
        if info["cash_offset"] is not None and info["cash_editable"]:
            self.vars[name]["cash"].set(str(gta5save.CASH_MAX))
        for key, _label, _suffix in gta5save.SKILLS:
            sk = info["skills"][key]
            if sk["offset"] is not None and sk["editable"]:
                self.vars[name]["skills"][key].set(str(gta5save.SKILL_MAX))

    def fill_max_all(self):
        for name in gta5save.CHARACTERS:
            self.fill_max_character(name)

    def apply_edits(self):
        if not self.current:
            return
        save: gta5save.Gta5Save = gta5save.Gta5Save.from_atom(self.raw_data)[0]
        changes = []
        try:
            for name in gta5save.CHARACTERS:
                info = save.characters[name]
                if not info["present"]:
                    continue
                raw_cash = self.vars[name]["cash"].get().strip().replace(",", "").replace("$", "")
                if raw_cash:
                    if not raw_cash.lstrip("-").isdigit():
                        raise ValueError("%s cash must be a whole number of dollars" % name)
                    value = int(raw_cash)
                    if value < 0:
                        raise ValueError("%s cash cannot be negative" % name)
                    if info["cash_offset"] is not None and value != info["cash"]:
                        old = save.set_cash(name, value)
                        changes.append({"character": name, "field": "cash", "old": old, "new": value})
                for key, label, _suffix in gta5save.SKILLS:
                    raw_val = self.vars[name]["skills"][key].get().strip()
                    if raw_val == "":
                        continue
                    if not raw_val.lstrip("-").isdigit():
                        raise ValueError("%s %s must be a whole number" % (name, label))
                    value = int(raw_val)
                    sk = info["skills"][key]
                    if sk["offset"] is not None and value != sk["value"]:
                        old = save.set_skill(name, key, value)
                        changes.append({"character": name, "field": key, "label": label,
                                        "old": old, "new": value})
            if not changes:
                messagebox.showinfo("GTA V Save Garage", "No values changed.")
                return
            new_data = save.finalize_encrypted()
            new_header = gta5save.build_save_header(self.raw_header, new_data)
            if not gta5save.verify_save_header(new_header, new_data):
                raise ValueError("rebuilt Save Game Header failed verification")
            checked = gta5save.check_cloud_data_atom(new_data)
            if not checked.checksum_ok:
                raise ValueError("encrypted output failed CHKS verification")
        except Exception as exc:
            messagebox.showerror("GTA V Save Garage", str(exc))
            return
        self.pending_data = new_data
        self.pending_header = new_header
        self.pending_changes = changes
        self.log("Prepared %d edit(s); CHKS 0x%08X, header rebuilt and verified." % (
            len(changes), save.chks_stored))
        self.show_review_page()
        self.goto(3)

    # ---- step 3: review and upload --------------------------------------
    def _build_page3(self):
        page = self.pages[3]
        ttk.Label(page, text="Review and send back to Xbox", style="TLabel",
                  font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(8, 6))
        wrap = ttk.Frame(page, style="Card.TFrame", padding=16)
        wrap.pack(fill="both", expand=True)
        self.review_txt = tk.Text(wrap, bg=CARD, fg=TEXT, relief="flat", font=("Consolas", 10),
                                  wrap="word", height=18)
        self.review_txt.pack(fill="both", expand=True)
        self.review_txt.configure(state="disabled")
        ttk.Label(page, text="Before upload, close GTA V on your Xbox. A backup of the cloud atom and\n"
                             "header is saved locally; both atoms are read back and verified after upload.",
                  style="TLabel", foreground=MUTED).pack(anchor="w", pady=(8, 0))
        self._footer(page, back=lambda: self.goto(2),
                     next_text="Upload to Xbox", next_cmd=self.upload)

    def show_review_page(self):
        c = self.current
        lines = []
        lines.append("Save slot : %s" % c["fileName"])
        lines.append("Save      : %s" % c["label"])
        lines.append("Data size : %d bytes (unchanged)" % len(self.pending_data))
        lines.append("")
        lines.append("Changes:")
        for ch in self.pending_changes:
            field = ch.get("label") or ("Cash ($)" if ch["field"] == "cash" else ch["field"])
            if ch["field"] == "cash":
                old_s, new_s = fmt_money(ch["old"]), fmt_money(ch["new"])
            else:
                old_s, new_s = str(ch["old"]), str(ch["new"])
            lines.append("  %-9s %-16s %s -> %s" % (ch["character"], field, old_s, new_s))
        lines.append("")
        lines.append("Encrypted Save Game Data atom ready.")
        lines.append("Save Game Header rebuilt for the new data hash and v1 chain.")
        self.review_txt.configure(state="normal")
        self.review_txt.delete("1.0", "end")
        self.review_txt.insert("1.0", "\n".join(lines))
        self.review_txt.configure(state="disabled")

    def upload(self):
        if not self.pending_data or not self.current:
            return
        if not messagebox.askyesno(
                "Upload to Xbox",
                "Upload the modified save to %s?\n\nMake sure GTA V is closed on the Xbox.\n"
                "A local backup of the old cloud save will be kept." % self.current["fileName"]):
            return

        def work():
            s = cli.Session(cli.default_data_dir())
            try:
                return cli.upload_atom(s, self.current["fileName"], "Save Game Data",
                                       self.pending_data, log=self.log)
            finally:
                s.close()

        def done(res):
            self.log("DONE: uploaded %s / %s (%d bytes). Backup: %s" % (
                res["fileName"], res["atom"], res["bytes"], res["backup"]))
            messagebox.showinfo(
                "GTA V Save Garage",
                "Uploaded and verified.\n\n%s\nHeader rebuilt: %s\nBackup: %s\n\n"
                "Start GTA V on your Xbox and load the save." % (
                    res["fileName"], "yes" if res.get("headerAtom") else "no", res["backup"]))

        self.bg("Upload", work, done)

    # ---- logging / background -------------------------------------------
    def log(self, message: str):
        def add():
            self.log_txt.configure(state="normal")
            self.log_txt.insert("end", str(message).rstrip() + "\n")
            self.log_txt.see("end")
            self.log_txt.configure(state="disabled")
        if threading.current_thread() is threading.main_thread():
            add()
        else:
            self.after(0, add)

    def bg(self, label, fn, done=None, on_error=None):
        with self._job_lock:
            if self._job_running:
                self.log("%s skipped: still busy with the previous task" % label)
                return
            self._job_running = True

        def release():
            with self._job_lock:
                self._job_running = False

        def run():
            try:
                result = fn()
                err = None
            except Exception as exc:
                result, err = None, exc
                self.log("%s failed: %s" % (label, exc))
                self.log(traceback.format_exc(limit=4))
            self.after(0, lambda: finish(result, err))

        def finish(result, err):
            release()
            if err is not None:
                if on_error is not None:
                    on_error()
                messagebox.showerror("GTA V Save Garage", "%s failed:\n\n%s" % (label, err))
            elif done is not None:
                done(result)

        threading.Thread(target=run, daemon=True).start()

    def on_close(self):
        try:
            if self.session is not None:
                self.session.close()
        except Exception:
            pass
        self.destroy()


def run():
    app = App()
    app.mainloop()
