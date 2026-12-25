"""Tkinter desktop window for RDR2 Save Garage - download, pick, edit, send back.

Made by DeepSeek & awheels619.
"""
from __future__ import annotations

import json
import threading
import traceback
from decimal import Decimal, InvalidOperation
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import cli, rdr2save, savegame

BG = "#f3efe7"
CARD = "#fbf9f4"
ACCENT = "#8c2f24"
TEXT = "#2a2622"
MUTED = "#7a7166"
MEDALS = ["completed, no medal", "bronze", "silver", "gold"]

STEPS = [
    ("Sign in", "Connect the Xbox app"),
    ("Get saves", "Download cloud saves, pick one"),
    ("Edit", "Cash, honor, stats, horse, missions"),
    ("Send back", "Encrypt and upload to Xbox"),
]


def describe(info):
    if info.get("status") == "other":
        return "not a save blob (%s)" % info.get("error", "")
    if info.get("status") == "unreadable":
        return "unknown bytes (%s)" % info.get("error", "")
    text = "AES-256-ECB encrypted" if info["status"] == "encrypted" else "plaintext"
    text += ", container=%s" % info.get("container")
    if info.get("chunks"):
        text += ", chunks=%d" % len(info["chunks"])
    if info.get("chks"):
        ok = sum(1 for c in info["chks"] if c["valid"])
        text += ", CHKS %d/%d valid" % (ok, len(info["chks"]))
    return text


def fmt_money(cents):
    if cents is None:
        return "not in this save"
    return "$%s" % (Decimal(cents) / 100).quantize(Decimal("0.01"))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RDR2 Save Garage - by DeepSeek & awheels619")
        self.geometry("1020x780")
        self.minsize(880, 660)
        self.configure(bg=BG)
        self.session = None
        self.entries: list[dict] = []
        self.saves: dict[str, dict] = {}      # fileName -> {dir, atoms, identity, label}
        self.selected: str | None = None
        self.identity: dict | None = None
        self.work_dec: Path | None = None
        self.work_enc: Path | None = None
        self.honor_base: int | None = None
        self.cash_base: str | None = None
        self.mission_rows: dict[str, dict] = {}
        self.step = 0
        self.max_step = 0
        self._job_lock = threading.Lock()
        self._job_running = False
        self._dirty = False
        self._loading_form = False
        self._build()
        self.goto(0)

    # ---- chrome ---------------------------------------------------------
    def _build(self):
        head = tk.Frame(self, bg=BG, padx=18, pady=12)
        head.pack(fill="x")
        tk.Label(head, text="RDR2 Save Garage", font=("Georgia", 20, "bold"),
                 bg=BG, fg=TEXT).pack(side="left")
        tk.Label(head, text="   Red Dead Redemption 2  \u00b7  Xbox cloud saves",
                 font=("Segoe UI", 10), bg=BG, fg=MUTED).pack(side="left", pady=(6, 0))
        tk.Label(head, text="by DeepSeek & awheels619", font=("Segoe UI", 9, "italic"),
                 bg=BG, fg=MUTED).pack(side="right", pady=(6, 0), padx=(8, 0))
        self.lbl_account = tk.Label(head, text="not signed in", font=("Segoe UI", 9),
                                    bg=BG, fg=MUTED)
        self.lbl_account.pack(side="right", pady=(6, 0))

        bar = tk.Frame(self, bg=BG, padx=18)
        bar.pack(fill="x")
        self.chips = []
        for i, (title, sub) in enumerate(STEPS):
            chip = tk.Frame(bar, bg=BG, cursor="hand2", padx=8, pady=6)
            chip.pack(side="left", fill="x", expand=True, padx=(0, 6))
            num = tk.Label(chip, text=str(i + 1), width=3, font=("Segoe UI", 11, "bold"),
                           bg=BG, fg=BG)
            num.pack(side="left", ipady=2)
            texts = tk.Frame(chip, bg=BG)
            texts.pack(side="left", padx=6)
            tt = tk.Label(texts, text=title, font=("Segoe UI", 10, "bold"), bg=BG, fg=TEXT, anchor="w")
            tt.pack(fill="x")
            ts = tk.Label(texts, text=sub, font=("Segoe UI", 8), bg=BG, fg=MUTED, anchor="w")
            ts.pack(fill="x")
            for w in (chip, num, texts, tt, ts):
                w.bind("<Button-1>", lambda _e, idx=i: self.chip_clicked(idx))
            self.chips.append({"frame": chip, "num": num, "texts": texts, "title": tt, "sub": ts})

        tk.Frame(self, bg="#d8d1c4", height=1).pack(fill="x", padx=18, pady=(4, 0))

        self.body = tk.Frame(self, bg=BG, padx=18, pady=10)
        self.body.pack(fill="both", expand=True)
        self.pages = [tk.Frame(self.body, bg=CARD, highlightbackground="#d8d1c4",
                               highlightthickness=1, padx=18, pady=14) for _ in STEPS]
        self._build_step1(self.pages[0])
        self._build_step2(self.pages[1])
        self._build_step3(self.pages[2])
        self._build_step4(self.pages[3])

        logf = tk.Frame(self, bg=BG, padx=18, pady=4)
        logf.pack(fill="x")
        tk.Label(logf, text="LOG", font=("Segoe UI", 8, "bold"), bg=BG, fg=MUTED).pack(anchor="w")
        lrow = tk.Frame(logf, bg=BG)
        lrow.pack(fill="x")
        self.log_txt = tk.Text(lrow, height=6, wrap="word", state="disabled",
                               font=("Consolas", 9), bg="#26221e", fg="#e9e2d4",
                               insertbackground="#e9e2d4", relief="flat")
        self.log_txt.pack(side="left", fill="x", expand=True)
        lsb = ttk.Scrollbar(lrow, orient="vertical", command=self.log_txt.yview)
        self.log_txt.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        tk.Frame(self, bg=BG, height=10).pack()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def page_head(self, page, title, sub):
        tk.Label(page, text=title, font=("Georgia", 16, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(page, text=sub, font=("Segoe UI", 9), bg=CARD, fg=MUTED,
                 justify="left", wraplength=920).pack(anchor="w", pady=(2, 10))

    def _footer(self, page, *, back, next_cmd, next_text="Next step \u2192"):
        foot = tk.Frame(page, bg=CARD)
        foot.pack(fill="x", side="bottom", pady=(10, 0))
        if back is not None:
            tk.Button(foot, text="\u2190 Back", font=("Segoe UI", 9), relief="flat",
                      bg="#e7ded0", padx=12, pady=5, command=back).pack(side="left")
        if next_cmd is not None:
            tk.Button(foot, text=next_text, font=("Segoe UI", 10, "bold"), relief="flat",
                      bg="#e9dfc9", activebackground="#dccfac", fg=TEXT, padx=14, pady=5,
                      command=next_cmd).pack(side="right")

    # ---- step 1: sign in ------------------------------------------------
    def _build_step1(self, page):
        self.page_head(page, "Step 1 \u2014 Sign in with the Xbox app",
                       "RDR2 Save Garage asks the Xbox app on this PC (Microsoft.GamingApp) for a "
                       "native Xbox Live token for your account. Credentials never pass through this window; "
                       "only Red Dead Redemption 2 storage is allowed.")
        box = tk.Frame(page, bg="#f4efe3", padx=14, pady=12, highlightbackground="#e3dbc9",
                       highlightthickness=1)
        box.pack(fill="x", pady=(0, 10))
        tk.Label(box, text="Xbox account", font=("Segoe UI", 9, "bold"), bg="#f4efe3",
                 fg=MUTED).pack(anchor="w")
        self.lbl_signin = tk.Label(box, text="Not signed in yet.", font=("Segoe UI", 11),
                                   bg="#f4efe3", fg=TEXT, justify="left")
        self.lbl_signin.pack(anchor="w", pady=(4, 0))
        bar = tk.Frame(page, bg=CARD)
        bar.pack(fill="x", pady=(4, 0))
        self.btn_signin = tk.Button(bar, text="Sign in with the Xbox app", font=("Segoe UI", 10, "bold"),
                                    bg=ACCENT, fg="white", activebackground="#6f251c",
                                    activeforeground="white", relief="flat", padx=16, pady=7,
                                    command=self.signin)
        self.btn_signin.pack(side="left")
        tk.Label(bar, text="  The Xbox app must be signed in to the account that owns your RDR2 saves.",
                 font=("Segoe UI", 8), bg=CARD, fg=MUTED).pack(side="left")
        self._footer(page, back=None, next_cmd=self.step1_next)

    # ---- step 2: get / choose save --------------------------------------
    def _build_step2(self, page):
        self.page_head(page, "Step 2 \u2014 Get your saves from Xbox and pick one",
                       "Downloads your Red Dead Redemption 2 cloud save containers, reads each save to name it "
                       "by its last completed mission and chapter, then lets you select the save to edit. "
                       "Saves are kept in the app's downloads folder.")
        bar = tk.Frame(page, bg=CARD)
        bar.pack(fill="x", pady=(0, 8))
        self.btn_get = tk.Button(bar, text="Download saves from Xbox", font=("Segoe UI", 10, "bold"),
                                 bg=ACCENT, fg="white", activebackground="#6f251c", activeforeground="white",
                                 relief="flat", padx=14, pady=6, command=self.download_cloud,
                                 state="disabled")
        self.btn_get.pack(side="left")
        self.btn_refresh = tk.Button(bar, text="Refresh list", font=("Segoe UI", 9),
                                     relief="flat", bg="#e7ded0", padx=12, pady=6, command=self.refresh,
                                     state="disabled")
        self.btn_refresh.pack(side="left", padx=6)
        self.lbl_dl = tk.Label(bar, text="Sign in first.", font=("Segoe UI", 9), bg=CARD, fg=MUTED)
        self.lbl_dl.pack(side="left", padx=8)

        treef = tk.Frame(page, bg=CARD)
        treef.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(treef, columns=("modified", "slot", "state"), show="tree headings",
                                 selectmode="browse", height=10)
        self.tree.heading("#0", text="Save (last completed mission)")
        self.tree.heading("modified", text="Cloud modified")
        self.tree.heading("slot", text="Container")
        self.tree.heading("state", text="Downloaded / details")
        self.tree.column("#0", width=360)
        self.tree.column("modified", width=150)
        self.tree.column("slot", width=140)
        self.tree.column("state", width=280)
        sb = ttk.Scrollbar(treef, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_pick_save)
        self.lbl_pick = tk.Label(page, text="No save selected.", font=("Segoe UI", 9),
                                 bg=CARD, fg=MUTED, anchor="w")
        self.lbl_pick.pack(fill="x", pady=(8, 0))
        self._footer(page, back=lambda: self.goto(0), next_cmd=self.step2_next,
                     next_text="Edit this save \u2192")

    # ---- step 3: edit ----------------------------------------------------
    def _build_step3(self, page):
        self.page_head(page, "Step 3 \u2014 Edit your save",
                       "Change what you want, then Apply edits. Every edit is written to the decrypted "
                       "payload, its CHKS checksums are recalculated, and an encrypted Xbox atom is prepared "
                       "for Step 4. Your downloaded original is never overwritten.")
        self.lbl_s3_save = tk.Label(page, text="No save selected.", font=("Georgia", 13, "bold"),
                                    bg=CARD, fg=TEXT, anchor="w")
        self.lbl_s3_save.pack(fill="x")
        self.lbl_s3_sub = tk.Label(page, text="", font=("Segoe UI", 9), bg=CARD, fg=MUTED, anchor="w")
        self.lbl_s3_sub.pack(fill="x", pady=(0, 10))

        form = tk.Frame(page, bg="#f4efe3", padx=14, pady=12, highlightbackground="#e3dbc9",
                        highlightthickness=1)
        form.pack(fill="x", pady=(0, 10))
        tk.Label(form, text="Cash ($)", font=("Segoe UI", 10, "bold"), bg="#f4efe3", fg=TEXT).grid(
            row=0, column=0, sticky="w", pady=4)
        self.var_cash = tk.StringVar()
        self.var_cash.trace_add('write', lambda *_: self._mark_dirty())
        self.ent_cash = ttk.Entry(form, textvariable=self.var_cash, width=24)
        self.ent_cash.grid(row=0, column=1, sticky="w", padx=8)
        self.lbl_cash_note = tk.Label(form, text="", font=("Segoe UI", 8), bg="#f4efe3", fg=MUTED)
        self.lbl_cash_note.grid(row=0, column=2, sticky="w")

        tk.Label(form, text="Honor", font=("Segoe UI", 10, "bold"), bg="#f4efe3", fg=TEXT).grid(
            row=1, column=0, sticky="w", pady=4)
        self.var_honor = tk.StringVar()
        self.var_honor.trace_add('write', lambda *_: self._mark_dirty())
        self.ent_honor = ttk.Entry(form, textvariable=self.var_honor, width=24)
        self.ent_honor.grid(row=1, column=1, sticky="w", padx=8)
        self.lbl_honor_note = tk.Label(form, text="", font=("Segoe UI", 8), bg="#f4efe3", fg=MUTED)
        self.lbl_honor_note.grid(row=1, column=2, sticky="w")
        form.columnconfigure(2, weight=1)

        opts = tk.Frame(page, bg="#f4efe3", padx=14, pady=10, highlightbackground="#e3dbc9",
                        highlightthickness=1)
        opts.pack(fill="x", pady=(0, 10))
        opt_head = tk.Frame(opts, bg="#f4efe3")
        opt_head.pack(fill="x", pady=(0, 4))
        tk.Label(opt_head, text="One-click max / unlock", font=("Segoe UI", 10, "bold"),
                 bg="#f4efe3", fg=TEXT).pack(side="left")
        tk.Button(opt_head, text="Select all three", font=("Segoe UI", 8),
                  bg=CARD, fg=TEXT, relief="flat", padx=8, pady=2,
                  command=self._select_all_max).pack(side="left", padx=10)
        self.var_max_arthur = tk.BooleanVar(value=False)
        self.var_max_horse = tk.BooleanVar(value=False)
        self.var_max_honor = tk.BooleanVar(value=False)
        for var in (self.var_max_arthur, self.var_max_horse, self.var_max_honor):
            var.trace_add('write', lambda *_: self._mark_dirty())
        tk.Checkbutton(opts, text="Max Arthur \u2014 Health / Stamina / Dead Eye rank 8, max points, full cores",
                       variable=self.var_max_arthur, bg="#f4efe3", fg=TEXT,
                       activebackground="#f4efe3", selectcolor=CARD, anchor="w").pack(fill="x")
        tk.Checkbutton(opts, text="Max horse \u2014 bonding 4, bond XP 2000, full health + stamina cores",
                       variable=self.var_max_horse, bg="#f4efe3", fg=TEXT,
                       activebackground="#f4efe3", selectcolor=CARD, anchor="w").pack(fill="x")
        tk.Checkbutton(opts, text="Max honor \u2014 unlock wide range and set +320",
                       variable=self.var_max_honor, bg="#f4efe3", fg=TEXT,
                       activebackground="#f4efe3", selectcolor=CARD, anchor="w",
                       command=self._max_honor_toggled).pack(fill="x")

        tk.Label(page, text="Completed missions \u2014 pick one and change its medal",
                 font=("Segoe UI", 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w", pady=(2, 4))
        mrow = tk.Frame(page, bg=CARD)
        mrow.pack(fill="both", expand=True)
        self.mtree = ttk.Treeview(mrow, columns=("code", "chapter", "medal"), show="headings",
                                  selectmode="browse", height=8)
        for col, title, width in (("code", "Code", 90), ("chapter", "Chapter / group", 230),
                                  ("medal", "Medal", 150)):
            self.mtree.heading(col, text=title)
            self.mtree.column(col, width=width)
        msb = ttk.Scrollbar(mrow, orient="vertical", command=self.mtree.yview)
        self.mtree.configure(yscrollcommand=msb.set)
        self.mtree.pack(side="left", fill="both", expand=True)
        msb.pack(side="right", fill="y")
        mbar = tk.Frame(page, bg=CARD)
        mbar.pack(fill="x", pady=(6, 0))
        tk.Label(mbar, text="Selected mission medal:", font=("Segoe UI", 9),
                 bg=CARD, fg=MUTED).pack(side="left")
        self.var_medal = tk.StringVar(value=MEDALS[1])
        self.cmb_medal = ttk.Combobox(mbar, textvariable=self.var_medal, values=MEDALS,
                                      state="readonly", width=20)
        self.cmb_medal.pack(side="left", padx=6)
        tk.Button(mbar, text="Set medal", font=("Segoe UI", 9), relief="flat", bg="#e7ded0",
                  padx=10, pady=3, command=self.set_medal_click).pack(side="left")
        self.lbl_s3_status = tk.Label(mbar, text="No changes applied yet.", font=("Segoe UI", 9),
                                      bg=CARD, fg=MUTED)
        self.lbl_s3_status.pack(side="left", padx=10)

        abar = tk.Frame(page, bg=CARD)
        abar.pack(fill="x", pady=(10, 0))
        self.btn_apply = tk.Button(abar, text="Apply edits + fix checksums + encrypt", font=("Segoe UI", 10, "bold"),
                                   bg=ACCENT, fg="white", activebackground="#6f251c", activeforeground="white",
                                   relief="flat", padx=14, pady=7, command=self.apply_edits)
        self.btn_apply.pack(side="left")
        self.btn_edit_more = tk.Button(abar, text="Inspect decrypted payload", font=("Segoe UI", 9),
                                       relief="flat", bg="#e7ded0", padx=12, pady=5,
                                       command=self.show_payload_info)
        self.btn_edit_more.pack(side="left", padx=8)
        self._footer(page, back=lambda: self.goto(1), next_cmd=self.step3_next,
                     next_text="Go to upload \u2192")

    # ---- step 4: send back -----------------------------------------------
    def _build_step4(self, page):
        self.page_head(page, "Step 4 \u2014 Send the edited save back to Xbox",
                       "Uploads the edited save to your Red Dead Redemption 2 Connected Storage container. "
                       "Close RDR2 first so it does not overwrite the change. The tool backs up the old data, "
                       "rebuilds the companion Save Game Header (data hash + chained hash), takes the cloud save "
                       "lock, writes both atoms, updates the manifest, then downloads both again to verify "
                       "them byte-for-byte.")
        form = tk.Frame(page, bg=CARD)
        form.pack(fill="x")
        tk.Label(form, text="Container", font=("Segoe UI", 10, "bold"), bg=CARD,
                 fg=MUTED).grid(row=0, column=0, sticky="w", pady=5)
        self.var_up_container = tk.StringVar()
        self.cmb_up_container = ttk.Combobox(form, textvariable=self.var_up_container,
                                             state="readonly", width=40)
        self.cmb_up_container.grid(row=0, column=1, sticky="w", padx=6)
        tk.Label(form, text="Atom", font=("Segoe UI", 10, "bold"), bg=CARD,
                 fg=MUTED).grid(row=1, column=0, sticky="w", pady=5)
        self.var_up_atom = tk.StringVar(value="Save Game Data")
        self.cmb_up_atom = ttk.Combobox(form, textvariable=self.var_up_atom, width=40,
                                        values=("Save Game Data", "Save Game Header"))
        self.cmb_up_atom.grid(row=1, column=1, sticky="w", padx=6)
        tk.Label(form, text="File to upload", font=("Segoe UI", 10, "bold"), bg=CARD,
                 fg=MUTED).grid(row=2, column=0, sticky="w", pady=5)
        self.var_up_file = tk.StringVar()
        uprow = tk.Frame(form, bg=CARD)
        uprow.grid(row=2, column=1, sticky="ew", padx=6, pady=5)
        ttk.Entry(uprow, textvariable=self.var_up_file, width=70).pack(side="left", fill="x", expand=True)
        tk.Button(uprow, text="Browse", font=("Segoe UI", 9), relief="flat", bg="#e7ded0",
                  padx=10, pady=3, command=self.browse4).pack(side="left", padx=(6, 0))
        form.columnconfigure(1, weight=1)

        act = tk.Frame(page, bg=CARD)
        act.pack(fill="x", pady=(12, 0))
        self.btn_upload = tk.Button(act, text="Upload to Xbox cloud", font=("Segoe UI", 10, "bold"),
                                    bg=ACCENT, fg="white", activebackground="#6f251c",
                                    activeforeground="white", relief="flat", padx=16, pady=7,
                                    command=self.upload)
        self.btn_upload.pack(side="left")
        self.btn_restore = tk.Button(act, text="Restore latest backup", font=("Segoe UI", 9),
                                     bg=CARD, fg=TEXT, relief="flat", padx=10, pady=6,
                                     command=self.restore_latest_backup)
        self.btn_restore.pack(side="right")
        self.lbl_up_status = tk.Label(act, text="Nothing uploaded yet in this session.",
                                      font=("Segoe UI", 9), bg=CARD, fg=MUTED)
        self.lbl_up_status.pack(side="left", padx=10)
        self._footer(page, back=lambda: self.goto(2), next_cmd=None)

    # ---- navigation -----------------------------------------------------
    def paint_chips(self):
        for i, c in enumerate(self.chips):
            if i == self.step:
                chip_bg, title_fg, sub_fg = ACCENT, "white", "#f0d9d4"
            elif i < self.step or i <= self.max_step:
                chip_bg, title_fg, sub_fg = "#e7ded0", TEXT, MUTED
            else:
                chip_bg, title_fg, sub_fg = "#ece6da", "#a39a8b", "#b9b1a3"
            c["frame"].configure(bg=BG)
            c["texts"].configure(bg=BG)
            c["num"].configure(bg=chip_bg, fg="white" if i == self.step else TEXT)
            c["title"].configure(bg=BG, fg=title_fg)
            c["sub"].configure(bg=BG, fg=sub_fg)

    def chip_clicked(self, idx):
        if idx > self.max_step:
            self.log("Complete step %d first." % (self.max_step + 1))
            return
        self.goto(idx)

    def goto(self, idx):
        for p in self.pages:
            p.pack_forget()
        self.step = idx
        self.pages[idx].pack(fill="both", expand=True)
        self.paint_chips()
        if idx == 2:
            self.load_edit_form()
        if idx == 3:
            self.prepare_upload()

    def _require_session(self):
        if self.session is None:
            messagebox.showinfo("RDR2 Save Garage", "Sign in with the Xbox app in Step 1 first.")
            self.goto(0)
            return False
        return True

    def step1_next(self):
        if not self._require_session():
            return
        self.goto(1)

    def step2_next(self):
        if not self.selected or self.selected not in self.saves:
            messagebox.showinfo("RDR2 Save Garage", "Pick a downloaded save in the list first.")
            return
        self.goto(2)

    def step3_next(self):
        if self.work_enc is None or not self.work_enc.is_file():
            messagebox.showinfo("RDR2 Save Garage", "Press 'Apply edits' in Step 3 first - it builds the encrypted file to upload.")
            return
        if self._dirty:
            if not messagebox.askyesno("RDR2 Save Garage", "You changed values after the last Apply. Upload the last applied file anyway?\n\nChoose No to go back and press Apply edits."):
                return
        self.goto(3)

    # ---- background jobs -------------------------------------------------
    def log(self, text):
        def add():
            self.log_txt.configure(state="normal")
            self.log_txt.insert("end", str(text) + "\n")
            self.log_txt.see("end")
            self.log_txt.configure(state="disabled")
        if threading.current_thread() is threading.main_thread():
            add()
        else:
            self.after(0, add)

    def bg(self, label, fn, done=None):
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
                self.log(traceback.format_exc(limit=3))
            self.after(0, lambda: finish(result, err))

        def finish(result, err):
            release()
            if err is not None:
                messagebox.showerror("RDR2 Save Garage", "%s failed:\n\n%s" % (label, err))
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

    # ---- step 1 ----------------------------------------------------------
    def signin(self):
        self.btn_signin.configure(state="disabled", text="Signing in...")
        self.lbl_signin.configure(text="Waiting for the Xbox app sign-in...")

        def work():
            return cli.Session(cli.default_data_dir())

        def done(s):
            self.session = s
            tag = s.broker.state.get("gamertag") or "(no gamertag)"
            text = "Signed in: %s   xuid=%s   scid=%s" % (tag, s.identity.xuid, s.target["scid"])
            self.lbl_signin.configure(text=text)
            self.lbl_account.configure(text="%s  \u00b7  xuid %s" % (tag, s.identity.xuid))
            self.btn_signin.configure(state="normal", text="Sign in with the Xbox app")
            self.btn_get.configure(state="normal")
            self.btn_refresh.configure(state="normal")
            self.log(text)
            self.max_step = max(self.max_step, 1)
            self.goto(1)
            self.refresh()

        self.bg("Sign in", work, done)

    # ---- step 2 ----------------------------------------------------------
    def refresh(self):
        if not self._require_session():
            return
        s = self.session
        self.log("reading RDR2 cloud containers and save names...")

        def work():
            return cli.collect_cloud(s, None)

        def done(res):
            _containers, entries = res
            self.entries = entries
            self.tree.delete(*self.tree.get_children())
            saves = [e for e in entries if str(e["container"].get("fileName")).upper().startswith("SRDR")]
            for e in saves:
                fn = str(e["container"].get("fileName"))
                label = e.get("label") or ("unreadable save (%s)" % fn)
                when = str(e["container"].get("clientFileTime") or "")[:19].replace("T", " ")
                self.tree.insert("", "end", iid=fn, text=label, values=(when, fn, "not downloaded yet"))
            non_saves = [str(e["container"].get("fileName")) for e in entries if e not in saves]
            self.lbl_dl.configure(text="%d RDR2 save(s) in cloud%s" % (
                len(saves), ("  (plus %s)" % ", ".join(non_saves)) if non_saves else ""))
            self.log("found %d RDR2 save(s), newest first: %s" % (
                len(saves), ", ".join(str(e["container"].get("fileName")) for e in saves) or "none"))
            self.max_step = max(self.max_step, 1)
        self.bg("List cloud saves", work, done)

    def download_cloud(self):
        if not self._require_session():
            return
        s = self.session
        self.log("downloading RDR2 saves from Xbox cloud...")

        def work():
            containers, entries = cli.collect_cloud(s, None)
            saves = [e for e in entries if str(e["container"].get("fileName")).upper().startswith("SRDR")]
            base = cli.default_data_dir() / "downloads"
            lines, saved = [], {}
            for e in saves:
                fn = str(e["container"].get("fileName"))
                cdir = base / cli.safe_name(fn)
                cdir.mkdir(parents=True, exist_ok=True)
                (cdir / "manifest.json").write_text(json.dumps(e["manifest"], indent=2), encoding="utf-8")
                rec = {"dir": cdir, "atoms": {}, "identity": e.get("identity"), "label": e.get("label")}
                lines.append("%s: %s" % (fn, rec["label"] or "unreadable"))
                for atom in e["atoms"]:
                    data = s.storage.download(atom["atom"])
                    if "size" in atom and atom["size"] != len(data):
                        raise cli.ToolError("Atom size differs from manifest: %s/%s" % (fn, atom["name"]))
                    path = cdir / (cli.safe_name(atom["name"]) + ".bin")
                    path.write_bytes(data)
                    rec["atoms"][atom["name"]] = path
                saved[fn] = rec
            return saves, saved, lines

        def done(res):
            saves, saved, lines = res
            self.saves.update(saved)
            self.tree.delete(*self.tree.get_children())
            for e in saves:
                fn = str(e["container"].get("fileName"))
                rec = saved.get(fn)
                if not rec:
                    continue
                when = str(e["container"].get("clientFileTime") or "")[:19].replace("T", " ")
                ident = rec.get("identity") or {}
                detail = "honor %s \u00b7 cash %s" % (
                    ident.get("honor"), fmt_money(ident.get("cash")))
                self.tree.insert("", "end", iid=fn, text=rec["label"] or ("unreadable save (%s)" % fn),
                                 values=(when, fn, detail))
            for line in lines:
                self.log(line)
            self.lbl_dl.configure(text="downloaded %d save(s) to %s" % (len(saved), cli.default_data_dir() / "downloads"))
            self.max_step = max(self.max_step, 2)
            if len(saved) == 1:
                only = next(iter(saved))
                self.tree.selection_set(only)
                self.tree.focus(only)
                self.selected = only
        self.bg("Download cloud saves", work, done)

    def _mark_dirty(self):
        if not self._loading_form:
            self._dirty = True
            if getattr(self, 'lbl_s3_status', None) is not None and self.work_enc and self.work_enc.is_file():
                self.lbl_s3_status.configure(text="Values changed - press Apply edits to rebuild the upload file.")

    def on_pick_save(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            self.selected = None
            self.lbl_pick.configure(text="No save selected.")
            return
        fn = sel[0]
        rec = self.saves.get(fn)
        if rec is None:
            self.lbl_pick.configure(text="%s is not downloaded yet - press 'Download saves from Xbox'." % fn)
            return
        if fn != self.selected:
            self.work_dec = None
            self.work_enc = None
            self.identity = None
        self.selected = fn
        ident = rec.get("identity") or {}
        self.lbl_pick.configure(text="Selected: %s  \u2014  %s  \u2014  honor %s, cash %s, %d completed mission(s)" % (
            fn, rec.get("label") or "?", ident.get("honor"), fmt_money(ident.get("cash")),
            ident.get("missions", 0)))

    # ---- step 3 ----------------------------------------------------------
    def selected_payload(self):
        rec = self.saves.get(self.selected or "")
        if not rec:
            raise cli.ToolError("pick a downloaded save in Step 2 first")
        hint = self.work_dec if self.work_dec and self.work_dec.is_file() else rec["atoms"].get("Save Game Data")
        if hint is None or not Path(hint).is_file():
            raise cli.ToolError("the save's Save Game Data file is missing - download again")
        raw = Path(hint).read_bytes()
        payload, encrypted = cli.load_payload(raw, "XBOX")
        return payload, encrypted

    def load_edit_form(self):
        if not self.selected or self.selected not in self.saves:
            return
        self._loading_form = True
        self._dirty = False
        try:
            self._load_edit_form_inner()
        finally:
            self._loading_form = False

    def _load_edit_form_inner(self):
        rec = self.saves[self.selected]
        try:
            payload, _enc = self.selected_payload()
            ident = cli.describe_save(payload)
        except Exception as exc:
            self.log("cannot read save fields: %s" % exc)
            return
        self.identity = ident
        self.lbl_s3_save.configure(text=ident.get("label") or "Unknown save")
        self.lbl_s3_sub.configure(text="%s  \u00b7  %d completed mission(s)  \u00b7  checksums %s" % (
            self.selected, ident.get("missions", 0),
            "OK" if not ident.get("bad_checksums") else "BAD: " + ", ".join(ident["bad_checksums"])))

        # cash
        if ident.get("cash") is None:
            self.var_cash.set("")
            self.ent_cash.configure(state="disabled")
            self.cash_base = None
            self.lbl_cash_note.configure(text="no cash stack in this save (nothing owned yet)")
        else:
            self.ent_cash.configure(state="normal")
            dollars = str(Decimal(ident["cash"]) / 100)
            self.cash_base = dollars
            self.var_cash.set(("%.2f" % Decimal(dollars)))
            self.lbl_cash_note.configure(text="currently " + fmt_money(ident["cash"]))
        # honor
        self.var_max_arthur.set(False)
        self.var_max_horse.set(False)
        self.var_max_honor.set(False)
        self.ent_honor.configure(state="normal")
        self.var_honor.set(str(ident.get("honor") if ident.get("honor") is not None else 0))
        self.honor_base = ident.get("honor")
        limit = ident.get("honor_limit", 240)
        self.lbl_honor_note.configure(text="range -%d..%d (current %s, rank %s/16)" % (
            limit, limit, ident.get("honor"), self.honor_rank(ident.get("honor") or 0)))

        # missions
        self.mtree.delete(*self.mtree.get_children())
        self.mission_rows = {}
        for m in ident.get("missions_detail", []):
            code = m["code"]
            medal = savegame.MEDAL_NAMES.get(m["medal"], str(m["medal"]))
            chapter = savegame.chapter_name(m.get("kind"))
            self.mtree.insert("", "end", iid=code, values=(
                code, "%s \u2014 %s" % (chapter, m["title"]), medal))
            self.mission_rows[code] = {"hash": savegame.joaat(code), "medal": medal,
                                       "title": m["title"]}
        if self.work_enc and self.work_enc.is_file():
            self.lbl_s3_status.configure(text="Encrypted atom ready: %s  (%d bytes). Go to Step 4 to upload." % (
                self.work_enc.name, self.work_enc.stat().st_size))
        else:
            self.lbl_s3_status.configure(text="No changes applied yet.")

    def _select_all_max(self):
        self.var_max_arthur.set(True)
        self.var_max_horse.set(True)
        self.var_max_honor.set(True)
        self._max_honor_toggled()

    def _max_honor_toggled(self):
        if self.var_max_honor.get():
            self.ent_honor.configure(state="disabled")
            if not self._loading_form:
                self.var_honor.set("320")
        else:
            self.ent_honor.configure(state="normal")
            if not self._loading_form and self.honor_base is not None:
                self.var_honor.set(str(self.honor_base))

    @staticmethod
    def honor_rank(honor: int) -> int:
        if honor <= -320:
            return 1
        if honor <= -280:
            return 2
        if honor <= -240:
            return 3
        if honor <= -200:
            return 4
        if honor <= -160:
            return 5
        if honor <= -120:
            return 6
        if honor <= -80:
            return 7
        if honor < 0:
            return 8
        if honor < 80:
            return 9
        if honor < 120:
            return 10
        if honor < 160:
            return 11
        if honor < 200:
            return 12
        if honor < 240:
            return 13
        if honor < 280:
            return 14
        if honor < 320:
            return 15
        return 16

    def set_medal_click(self):
        sel = self.mtree.selection()
        if not sel:
            messagebox.showinfo("RDR2 Save Garage", "Pick a mission in the list first.")
            return
        code = sel[0]
        medal = self.var_medal.get()
        values = list(self.mtree.item(code, "values"))
        if values[2] != medal:
            self._dirty = True
        values[2] = medal
        self.mtree.item(code, values=values)
        self.lbl_s3_status.configure(text="%s set to %s - press Apply edits" % (code, medal))

    def apply_edits(self):
        if not self.selected:
            return
        try:
            payload, _enc = self.selected_payload()
        except Exception as exc:
            messagebox.showerror("RDR2 Save Garage", str(exc))
            return
        # gather edits vs current save
        cash = None
        if self.cash_base is not None:
            text = self.var_cash.get().strip().replace("$", "").replace(",", "")
            try:
                new_dollars = Decimal(text)
            except InvalidOperation:
                messagebox.showerror("RDR2 Save Garage", "Cash is not a number: %r" % self.var_cash.get())
                return
            if new_dollars != Decimal(self.cash_base):
                cash = str(new_dollars)
        max_honor = bool(self.var_max_honor.get())
        honor = None
        if not max_honor:
            honor_text = self.var_honor.get().strip()
            try:
                new_honor = int(honor_text)
            except ValueError:
                messagebox.showerror("RDR2 Save Garage", "Honor must be a whole number.")
                return
            honor = new_honor if new_honor != self.honor_base else None
        max_arthur = bool(self.var_max_arthur.get())
        max_horse = bool(self.var_max_horse.get())
        medals = []
        for code, row in self.mission_rows.items():
            cur = self.mtree.item(code, "values")[2]
            if cur != row["medal"]:
                medals.append("%s=%s" % (code, cur))
        if cash is None and honor is None and not medals and not max_arthur and not max_horse and not max_honor:
            self.lbl_s3_status.configure(text="No changes to apply." + (
            " (previously applied edit is still ready to upload)" if self.work_enc and self.work_enc.is_file() else ""))
            return
        s = self.session

        def work():
            res = cli.apply_edits(payload, cash=cash, honor=honor, medals=medals,
                                  max_arthur=max_arthur, max_horse=max_horse, max_honor=max_honor)
            new_payload = res.pop("payload")
            rec = self.saves[self.selected]
            dec_path = rec["dir"] / "edited.dec"
            enc_path = rec["dir"] / "edited.bin"
            dec_path.write_bytes(new_payload)
            enc_path.write_bytes(rdr2save.encrypt_file(new_payload, "XBOX"))
            new_ident = cli.describe_save(new_payload)
            return res, dec_path, enc_path, new_ident

        def done(res):
            info, dec_path, enc_path, new_ident = res
            self.work_dec, self.work_enc = dec_path, enc_path
            self.saves[self.selected]["identity"] = new_ident
            self.saves[self.selected]["label"] = new_ident.get("label")
            for item in self.tree.get_children():
                if item == self.selected:
                    self.tree.item(item, text=new_ident.get("label") or item)
            self.identity = new_ident
            summary = []
            if info.get("cash") is not None:
                summary.append("cash=$%s" % info["cash"])
            if info.get("honor") is not None:
                summary.append("honor=%s" % info["honor"])
            for m in info.get("medals", []):
                summary.append("%s=%s" % (m["code"], savegame.MEDAL_NAMES.get(m["medal"], m["medal"])))
            if info.get("max_arthur"):
                summary.append("max Arthur (rank 8 + cores)")
            if info.get("max_horse"):
                summary.append("max horse (bonding 4 + cores)")
            if info.get("max_honor"):
                summary.append("max honor (+320)")
            self.log("applied edits: " + (", ".join(summary) or "checksums only") +
                     "  ->  " + str(enc_path))
            self.log("checksums after edit: %s" % (
                "all valid" if not info.get("bad_checksums") else "BAD " + ", ".join(info["bad_checksums"])))
            self.max_step = max(self.max_step, 3)
            self.load_edit_form()
            self.lbl_s3_status.configure(text="Applied: %s  \u00b7  encrypted atom ready (%d bytes)" % (
                ", ".join(summary) or "checksums fixed", enc_path.stat().st_size))
        self.lbl_s3_status.configure(text="Applying edits...")
        self.bg("Apply edits", work, done)

    def show_payload_info(self):
        if not self.selected:
            return
        path = self.work_dec if self.work_dec and self.work_dec.is_file() else None
        if path is None:
            rec = self.saves[self.selected]
            path = rec["atoms"].get("Save Game Data")
            if path is None:
                return
            try:
                raw = Path(path).read_bytes()
                payload, _ = cli.load_payload(raw, "XBOX")
                path = rec["dir"] / "current.dec"
                path.write_bytes(payload)
            except Exception as exc:
                self.log("cannot decrypt: %s" % exc)
                return
        try:
            info = rdr2save.inspect_bytes(Path(path).read_bytes(), "XBOX")
            self.log("payload %s: %s" % (path, describe(info)))
        except Exception as exc:
            self.log("inspect failed: %s" % exc)

    # ---- step 4 ------------------------------------------------------------
    def prepare_upload(self):
        names = [fn for fn in self.saves] + [str(e["container"].get("fileName")) for e in self.entries]
        names = list(dict.fromkeys(names))
        if names:
            self.cmb_up_container.configure(values=names)
        if self.selected:
            self.var_up_container.set(self.selected)
            self.var_up_atom.set("Save Game Data")
            if self.work_enc and self.work_enc.is_file():
                self.var_up_file.set(str(self.work_enc))
                self.log("Step 4 ready: upload %s as %s / %s" % (
                    self.work_enc.name, self.selected, self.var_up_atom.get()))
            else:
                self.log("Step 4 needs Apply edits in Step 3 first.")

    def browse4(self):
        path = filedialog.askopenfilename(title="Choose the encrypted atom to upload")
        if path:
            self.var_up_file.set(path)

    def restore_latest_backup(self):
        if not self._require_session():
            return
        s = self.session
        backups = cli.list_backups(s.data_dir)
        if not backups:
            messagebox.showinfo("RDR2 Save Garage", "No local upload backups were found.")
            return
        b = backups[0]
        ok = messagebox.askyesno(
            "Restore latest backup?",
            "Upload this local backup back to Xbox cloud storage?\n\n"
            "  Backup: %s\n  Container: %s\n  Atom: %s (%d bytes, header=%s)\n\n"
            "Close RDR2 first. The tool backs up the current cloud data, rebuilds/verifies "
            "the Save Game Header and reads both atoms back after writing." % (
                b['name'], b['fileName'] or '(from upload.txt)', b['atom'], b['bytes'],
                'yes' if b['hasHeader'] else 'no'))
        if not ok:
            return
        self.btn_upload.configure(state="disabled")
        self.btn_restore.configure(state="disabled")
        self.lbl_up_status.configure(text="Restoring backup...")

        def work():
            return cli.restore_backup(s, b['dir'], b['fileName'], log=self.log)

        def done(res):
            self.btn_upload.configure(state="normal")
            self.btn_restore.configure(state="normal")
            self.lbl_up_status.configure(text="Restored: %s / %s" % (res["fileName"], res["atom"]))
            self.log("RESTORED backup %s -> %s / %s (old cloud state backed up to %s)" % (
                b['name'], res["fileName"], res["atom"], res["backup"]))
            messagebox.showinfo("RDR2 Save Garage",
                                "Backup restored and verified.\n\n%s / %s\nFrom: %s" % (
                                    res["fileName"], res["atom"], b['name']))
        self.bg("Restore backup", work, done)

    def upload(self):
        if not self._require_session():
            return
        container = self.var_up_container.get().strip()
        atom = self.var_up_atom.get().strip()
        path = self.var_up_file.get().strip()
        if not container:
            messagebox.showinfo("RDR2 Save Garage", "Choose a container (Step 2 download first).")
            return
        if not path or not Path(path).is_file():
            messagebox.showinfo("RDR2 Save Garage", "Choose the file to upload (Apply edits creates edited.bin).")
            return
        data = Path(path).read_bytes()
        info = rdr2save.inspect_bytes(data, "XBOX")
        warn = ""
        if info.get("status") != "encrypted":
            warn = ("\n\nWARNING: this file does not look like an Xbox AES-256-ECB encrypted atom "
                    "(%s). The cloud save may become unreadable." % describe(info))
        ok = messagebox.askyesno(
            "Upload to Xbox cloud?",
            "Ready to replace this atom in your RDR2 cloud save:\n\n"
            "  Container: %s\n  Atom: %s\n  File: %s (%d bytes)%s\n\n"
            "Close RDR2 on your Xbox before continuing. A backup of the old atom is saved locally "
            "and the upload is read back and verified." % (container, atom, path, len(data), warn))
        if not ok:
            return
        s = self.session
        self.btn_upload.configure(state="disabled")
        self.lbl_up_status.configure(text="Uploading...")

        def work():
            return cli.upload_atom(s, container, atom, data, log=self.log)

        def done(res):
            self.btn_upload.configure(state="normal")
            self.lbl_up_status.configure(text="Uploaded and verified: %s / %s" % (res["fileName"], res["atom"]))
            self.log("DONE: uploaded %s / %s (%d bytes). Old atom backed up to %s" % (
                res["fileName"], res["atom"], res["bytes"], res["backup"]))
            messagebox.showinfo("RDR2 Save Garage",
                                "Uploaded and verified.\n\n%s / %s\nBackup: %s\n\n"
                                "Start RDR2 on your Xbox and load the save." % (
                                    res["fileName"], res["atom"], res["backup"]))
        self.bg("Upload", work, done)


def run():
    app = App()
    app.mainloop()
