"""Crash WoC PS2 Disc: the extract and build of ps2_disc.py in a window.

Choose the original disc image (.bin or .iso) and a folder. Extract writes every file of the disc into the folder,
the entries of ATS.DAT, CHARS.DAT and SFX.DAT as loose files. Build writes a new image (.iso or .bin) from the
original with the files of the folder that changed.
"""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ps2_disc as pd  # noqa: E402
import rnc_pack  # noqa: E402

TITLE = "Crash WoC PS2 Disc"
HELP = ("Unpacks the disc image of the PS2 version of Crash Bandicoot: The Wrath of Cortex into a folder, with "
        "the archives ATS.DAT, CHARS.DAT and SFX.DAT as loose files (ats\\..., chars\\..., sfx\\...), and builds "
        "a playable image again with the files you changed. Only the changed files are written again: with no "
        "change the new image is identical to the original. The game runs from a CD only: the new image (.iso, "
        "or .bin with its .cue) can be up to about 700 MB; the original uses about 525.")


class App:
    def __init__(self, root: tk.Tk, start: list[str]):
        self.root = root
        self.msgs: queue.Queue = queue.Queue()
        self.busy = False
        root.title(TITLE)
        root.minsize(720, 480)
        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)

        help_label = ttk.Label(frm, text=HELP, wraplength=700, justify="left")
        help_label.pack(fill="x")
        frm.bind("<Configure>", lambda e: help_label.configure(wraplength=max(300, e.width - 20)))

        grid = ttk.Frame(frm)
        grid.pack(fill="x", pady=(10, 4))
        grid.columnconfigure(1, weight=1)
        self.image = tk.StringVar()
        self.folder = tk.StringVar()
        self.out = tk.StringVar()
        rows = (("Original image:", self.image, self.pick_image),
                ("Folder:", self.folder, self.pick_folder),
                ("New image:", self.out, self.pick_out))
        for r, (label, var, cmd) in enumerate(rows):
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Entry(grid, textvariable=var).grid(row=r, column=1, sticky="ew", padx=6, pady=2)
            ttk.Button(grid, text="Choose…", command=cmd).grid(row=r, column=2, pady=2)

        self.pack_rnc = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text="Pack changed entries of CHARS.DAT with RNC, as on the disc (slower, smaller)",
                        variable=self.pack_rnc).pack(anchor="w", pady=2)
        self.keep_order = tk.BooleanVar(value=False)
        ttk.Checkbutton(frm, text="Keep the disc's order: files after one that grows shift forward (else they "
                                  "stay, and a file that grows moves to the end or makes room)",
                        variable=self.keep_order).pack(anchor="w", pady=2)

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=4)
        self.b_extract = ttk.Button(btns, text="Extract to folder", command=self.extract)
        self.b_extract.pack(side="left")
        self.b_build = ttk.Button(btns, text="Build new image", command=self.build)
        self.b_build.pack(side="left", padx=6)
        self.b_info = ttk.Button(btns, text="List files", command=self.info)
        self.b_info.pack(side="left")

        self.log = tk.Text(frm, height=12, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        for p in start:
            p = Path(p)
            if p.is_dir():
                self.folder.set(str(p))
            elif p.suffix.lower() in (".bin", ".iso"):
                self.image.set(str(p))
        root.after(100, self.poll)

    # ---------------------------------------------------------------- helpers
    def say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def poll(self) -> None:
        while True:
            try:
                msg = self.msgs.get_nowait()
            except queue.Empty:
                break
            if msg is None:
                self.busy = False
                for b in (self.b_extract, self.b_build, self.b_info):
                    b.state(["!disabled"])
            else:
                self.say(msg)
        self.root.after(100, self.poll)

    def start(self, what: str, fn, *args) -> None:
        self.busy = True
        for b in (self.b_extract, self.b_build, self.b_info):
            b.state(["disabled"])
        self.say(what)

        def work() -> None:
            try:
                fn(*args)
            except (pd.DiscError, rnc_pack.RncError, OSError, ValueError) as e:
                self.msgs.put(f"Error: {e}")
            except Exception as e:  # noqa: BLE001 - shown, not lost
                self.msgs.put(f"Unexpected error: {e!r}")
            self.msgs.put(None)

        threading.Thread(target=work, daemon=True).start()

    def _image(self) -> Path | None:
        p = Path(self.image.get().strip().strip('"'))
        if not self.image.get().strip() or not p.is_file():
            messagebox.showinfo(TITLE, "Choose the original disc image (.bin or .iso).")
            return None
        return p

    def _folder(self) -> Path | None:
        if not self.folder.get().strip():
            messagebox.showinfo(TITLE, "Choose a folder.")
            return None
        return Path(self.folder.get().strip().strip('"'))

    # ---------------------------------------------------------------- actions
    def pick_image(self) -> None:
        p = filedialog.askopenfilename(title="Original disc image",
                                       filetypes=[("Disc images", "*.bin *.iso"), ("All files", "*.*")])
        if p:
            self.image.set(p)
            if not self.out.get():
                q = Path(p)
                self.out.set(str(q.with_name(q.stem + "_mod.iso")))

    def pick_folder(self) -> None:
        p = filedialog.askdirectory(title="Folder")
        if p:
            self.folder.set(p)

    def pick_out(self) -> None:
        p = filedialog.asksaveasfilename(title="New image", defaultextension=".iso",
                                         filetypes=[("ISO image", "*.iso"), ("CD image (.bin + .cue)", "*.bin")])
        if p:
            self.out.set(p)

    def info(self) -> None:
        if self.busy:
            return
        img = self._image()
        if img:
            self.start(f"Files of {img.name}:", pd.info, img, self.msgs.put)

    def extract(self) -> None:
        if self.busy:
            return
        img, folder = self._image(), None
        if img:
            folder = self._folder()
        if not (img and folder):
            return
        if folder.is_dir() and any(folder.iterdir()):
            if not messagebox.askyesno(TITLE, f"{folder} is not empty. Files already there are kept (they may be "
                                              "your changes) and the others are added. Go on?"):
                return

        def run() -> None:
            r = pd.extract(img, folder, self.msgs.put)
            self.msgs.put(f"Done: {r['files']} files" + (f" ({r['kept']} already there kept)" if r["kept"] else "")
                          + ". Change files in the folder, then build a new image.")

        self.start(f"Extracting {img.name} into {folder}…", run)

    def build(self) -> None:
        if self.busy:
            return
        img, folder = self._image(), None
        if img:
            folder = self._folder()
        if not (img and folder):
            return
        out = Path(self.out.get().strip().strip('"')) if self.out.get().strip() else None
        if out is None or out.suffix.lower() not in (".iso", ".bin"):
            messagebox.showinfo(TITLE, "Choose the new image: a name ending in .iso or .bin.")
            return
        if out.exists() and not messagebox.askyesno(TITLE, f"{out.name} exists. Replace it?"):
            return

        def run() -> None:
            r = pd.build(img, folder, out, self.msgs.put, pack=self.pack_rnc.get(), keep_order=self.keep_order.get())
            n = len(r["files"]) + len(r["entries"]) + len(r["added"])
            for k in r["files"] + r["entries"]:
                self.msgs.put(f"  changed: {k}")
            for k in r["added"]:
                self.msgs.put(f"  added: {k}")
            self.msgs.put(f"Done: {out} ({r['sectors']} sectors), " +
                          (f"{n} file(s) changed or added." if n else "no changes (identical to the original)."))

        self.start(f"Building {out.name}…", run)


def main() -> None:
    root = tk.Tk()
    App(root, sys.argv[1:])
    root.mainloop()


if __name__ == "__main__":
    main()
