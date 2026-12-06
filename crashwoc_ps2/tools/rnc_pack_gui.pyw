"""Crash WoC PS2 RNC Pack: the packer and unpacker of rnc_pack.py in a window.

Add files or a folder (every .gsc under it, or the names given in the pattern box), choose an output folder, then
Compress or Decompress. Every file packed is unpacked again and compared before it is written. Files and folders
given on the command line (or dropped on the program) are added at start.
"""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rnc_pack as rp  # noqa: E402

TITLE = "Crash WoC PS2 RNC Pack"
HELP = ("Compresses and decompresses the RNC-packed files of the PS2 version of Crash Bandicoot: The Wrath of "
        "Cortex (the .gsc scenes). The game reads a scene packed or unpacked; packing a changed scene again makes "
        "it small, as on the original disc. Every file packed is checked by unpacking it again. A file already "
        "packed (when compressing) or not packed (when decompressing) is copied as it is.")


class App:
    def __init__(self, root: tk.Tk, start: list[str]):
        self.root = root
        self.items: list[tuple[Path, Path]] = []  # (file, name under the output folder)
        self.msgs: queue.Queue = queue.Queue()
        self.busy = False
        root.title(TITLE)
        root.minsize(720, 480)
        frm = ttk.Frame(root, padding=10)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text=HELP, wraplength=700, justify="left").pack(fill="x")
        frm.bind("<Configure>", lambda e: frm.winfo_children()[0].configure(wraplength=max(300, e.width - 20)))

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(10, 4))
        ttk.Button(row, text="Add files…", command=self.add_files).pack(side="left")
        ttk.Button(row, text="Add folder…", command=self.add_folder).pack(side="left", padx=4)
        ttk.Button(row, text="Clear", command=self.clear).pack(side="left")
        ttk.Label(row, text="Folder pattern:").pack(side="left", padx=(16, 4))
        self.pattern = tk.StringVar(value="*.gsc")
        ttk.Entry(row, textvariable=self.pattern, width=12).pack(side="left")

        self.listbox = tk.Listbox(frm, height=7)
        self.listbox.pack(fill="x", pady=4)

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Output folder:").pack(side="left")
        self.out = tk.StringVar()
        ttk.Entry(row, textvariable=self.out).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(row, text="Choose…", command=self.pick_out).pack(side="left")

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=4)
        self.b_pack = ttk.Button(btns, text="Compress", command=lambda: self.run(True))
        self.b_pack.pack(side="left")
        self.b_unpack = ttk.Button(btns, text="Decompress", command=lambda: self.run(False))
        self.b_unpack.pack(side="left", padx=6)

        self.log = tk.Text(frm, height=10, wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        for p in start:
            self.add(Path(p))
        root.after(100, self.poll)

    # ---------------------------------------------------------------- helpers
    def say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def add(self, p: Path) -> None:
        if p.is_dir():
            found = rp.find_files(p, self.pattern.get().strip() or "*")
            if not found:
                self.say(f"No file matching {self.pattern.get()} in {p}")
            for f in found:
                self.items.append((f, Path(p.name) / f.relative_to(p)))
                self.listbox.insert("end", str(f))
        elif p.is_file():
            self.items.append((p, Path(p.name)))
            self.listbox.insert("end", str(p))

    def poll(self) -> None:
        while True:
            try:
                msg = self.msgs.get_nowait()
            except queue.Empty:
                break
            if msg is None:
                self.busy = False
                for b in (self.b_pack, self.b_unpack):
                    b.state(["!disabled"])
            else:
                self.say(msg)
        self.root.after(100, self.poll)

    # ---------------------------------------------------------------- actions
    def add_files(self) -> None:
        for p in filedialog.askopenfilenames(title="Files", filetypes=[("Scenes", "*.gsc"), ("All files", "*.*")]):
            self.add(Path(p))

    def add_folder(self) -> None:
        p = filedialog.askdirectory(title="Folder")
        if p:
            self.add(Path(p))

    def clear(self) -> None:
        self.items.clear()
        self.listbox.delete(0, "end")

    def pick_out(self) -> None:
        p = filedialog.askdirectory(title="Output folder")
        if p:
            self.out.set(p)

    def run(self, packing: bool) -> None:
        if self.busy:
            return
        if not self.items:
            messagebox.showinfo(TITLE, "Add files or a folder first.")
            return
        out = self.out.get().strip().strip('"')
        if not out:
            messagebox.showinfo(TITLE, "Choose an output folder.")
            return
        out = Path(out)
        jobs = [(src, out / name) for src, name in self.items]
        if any(src.resolve() == dst.resolve() for src, dst in jobs):
            messagebox.showerror(TITLE, "The output folder would overwrite the input files: choose another one.")
            return
        self.busy = True
        for b in (self.b_pack, self.b_unpack):
            b.state(["disabled"])
        self.say(("Compressing" if packing else "Decompressing") + f" {len(jobs)} file(s) into {out}")
        threading.Thread(target=self.work, args=(jobs, packing), daemon=True).start()

    def work(self, jobs: list[tuple[Path, Path]], packing: bool) -> None:
        bad = 0
        for src, dst in jobs:
            try:
                self.msgs.put(rp.pack_file(src, dst) if packing else rp.unpack_file(src, dst))
            except (OSError, rp.RncError) as e:
                bad += 1
                self.msgs.put(f"{src.name}: error: {e}")
        self.msgs.put(f"Done: {len(jobs) - bad} written" + (f", {bad} failed" if bad else "") + ".")
        self.msgs.put(None)


def main() -> None:
    root = tk.Tk()
    App(root, sys.argv[1:])
    root.mainloop()


if __name__ == "__main__":
    main()
