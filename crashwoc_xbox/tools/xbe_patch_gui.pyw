"""Crash WoC Xbox XBE Patch: the loose-files patch of xbe_patch.py in a window.

Choose the extracted game folder (the one with default.xbe or demo.xbe and Crashdat\\) or an .xbe: the window shows
the version of each XBE (NTSC, PAL or demo) and whether it is patched, and applies or removes the patch.
A path given on the command line (or a folder / .xbe dropped on the program) is opened at start.
"""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xbe_patch as xp  # noqa: E402

TITLE = "Crash WoC Xbox XBE Patch"
HELP = ("Patches the Xbox executable of Crash Bandicoot: The Wrath of Cortex so that the game reads a loose file in "
        "Crashdat\\ before the copy inside the .dat archives: a modded file is then just copied in its place. "
        "Supported: NTSC (USA), PAL (Europe) and the demo of 2002-07-22. The patched XBE runs on a modded console "
        "or in an emulator such as Cxbx-Reloaded; removing the patch gives back the original file exactly.")


class App:
    def __init__(self, root: tk.Tk, start: str | None):
        self.root = root
        self.files: dict[str, Path] = {}
        root.title(TITLE)
        root.minsize(720, 460)
        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text=HELP, wraplength=700, justify="left").pack(fill="x")
        frm.bind("<Configure>", lambda e: frm.winfo_children()[0].configure(wraplength=max(300, e.width - 20)))

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(10, 4))
        ttk.Label(row, text="Game folder or .xbe:").pack(side="left")
        self.path = tk.StringVar(value=start or "")
        ent = ttk.Entry(row, textvariable=self.path)
        ent.pack(side="left", fill="x", expand=True, padx=6)
        ent.bind("<Return>", lambda e: self.refresh())
        ttk.Button(row, text="Folder…", command=self.pick_folder).pack(side="left")
        ttk.Button(row, text="File…", command=self.pick_file).pack(side="left", padx=(4, 0))

        cols = ("version", "state", "notes")
        self.tree = ttk.Treeview(frm, columns=cols, show="tree headings", height=5, selectmode="browse")
        self.tree.heading("#0", text="File")
        self.tree.column("#0", width=120, stretch=False)
        for c, w in zip(cols, (150, 80, 330)):
            self.tree.heading(c, text=c.capitalize())
            self.tree.column(c, width=w, stretch=c == "notes")
        self.tree.pack(fill="x", pady=4)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.update_buttons())

        opts = ttk.Frame(frm)
        opts.pack(fill="x", pady=4)
        self.backup = tk.BooleanVar(value=True)
        self.force = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Keep a copy of the original (<name>.xbe.orig)", variable=self.backup).pack(
            side="left")
        ttk.Checkbutton(opts, text="Try an unsupported version", variable=self.force,
                        command=self.update_buttons).pack(side="left", padx=12)

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=4)
        self.b_patch = ttk.Button(btns, text="Apply patch", command=self.do_patch)
        self.b_patch.pack(side="left")
        self.b_unpatch = ttk.Button(btns, text="Remove patch", command=self.do_unpatch)
        self.b_unpatch.pack(side="left", padx=6)
        ttk.Button(btns, text="Refresh", command=self.refresh).pack(side="left")

        self.log = tk.Text(frm, height=9, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        self.update_buttons()
        if start:
            self.refresh()

    # ---------------------------------------------------------------- helpers
    def say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def selected(self) -> tuple[Path, dict] | None:
        sel = self.tree.selection()
        if not sel:
            return None
        p = self.files[sel[0]]
        try:
            return p, xp.describe(p.read_bytes())
        except (OSError, xp.PatchError):
            return p, {}

    def update_buttons(self) -> None:
        s = self.selected()
        d = s[1] if s else {}
        can_patch = bool(d) and not d["patched"] and d["signatures"] == "found" and (
            d["supported"] or self.force.get())
        self.b_patch.state(["!disabled"] if can_patch else ["disabled"])
        self.b_unpatch.state(["!disabled"] if d and d["patched"] else ["disabled"])

    # ---------------------------------------------------------------- actions
    def pick_folder(self) -> None:
        p = filedialog.askdirectory(title="Extracted game folder")
        if p:
            self.path.set(p)
            self.refresh()

    def pick_file(self) -> None:
        p = filedialog.askopenfilename(title="Game executable", filetypes=[("Xbox executable", "*.xbe"),
                                                                            ("All files", "*.*")])
        if p:
            self.path.set(p)
            self.refresh()

    def refresh(self) -> None:
        keep = self.tree.selection()
        keep = self.files.get(keep[0]) if keep else None
        self.tree.delete(*self.tree.get_children())
        self.files.clear()
        raw = self.path.get().strip().strip('"')
        if not raw:
            return
        xbes = xp.find_xbes(Path(raw))
        if not xbes:
            self.say(f"No .xbe found in {raw}")
            self.update_buttons()
            return
        for p in xbes:
            try:
                d = xp.describe(p.read_bytes())
                version = d["version"] if d["supported"] else "unknown"
                state = "patched" if d["patched"] else "original"
                notes = []
                if not d["supported"]:
                    notes.append(d["version"])
                elif not d["retail"]:
                    notes.append("differs from the retail file")
                if d["supported"] and not d["run_in_emulator"]:
                    notes.append("not yet started in an emulator with the patch")
                if not d["patched"] and d["signatures"] != "found":
                    notes.append(d["signatures"])
            except (OSError, xp.PatchError) as e:
                version, state, notes = "-", "unreadable", [str(e)]
            iid = self.tree.insert("", "end", text=p.name, values=(version, state, "; ".join(notes)))
            self.files[iid] = p
            if p == keep or (keep is None and len(self.files) == 1):
                self.tree.selection_set(iid)
        if not self.tree.selection():
            self.tree.selection_set(next(iter(self.files)))
        self.update_buttons()

    def do_patch(self) -> None:
        s = self.selected()
        if not s:
            return
        p, d = s
        if not d["supported"] and not messagebox.askyesno(
                TITLE, f"{p.name} is not a supported version ({d['version']}).\n\nPatch it anyway? Every signature "
                       "was found, but this version was never tried."):
            return
        try:
            for line in xp.patch_file(p, force=self.force.get(), backup=self.backup.get()):
                self.say(line)
        except (OSError, xp.PatchError) as e:
            self.say(f"{p.name}: error: {e}")
            messagebox.showerror(TITLE, f"{p.name}: {e}")
        self.refresh()

    def do_unpatch(self) -> None:
        s = self.selected()
        if not s:
            return
        p = s[0]
        try:
            for line in xp.unpatch_file(p):
                self.say(line)
        except (OSError, xp.PatchError) as e:
            self.say(f"{p.name}: error: {e}")
            messagebox.showerror(TITLE, f"{p.name}: {e}")
        self.refresh()


def main() -> None:
    root = tk.Tk()
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()


if __name__ == "__main__":
    main()
