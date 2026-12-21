"""Game Spoofer Launcher — visual preview only. No HWID or system changes."""

import tkinter as tk
from tkinter import messagebox

BG = "#101319"
PANEL = "#1a202b"
TEXT = "#edf1f7"
MUTED = "#9aa6b8"
ACCENT = "#6aa8ff"


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Game Spoofer Launcher — Preview")
        self.geometry("560x430")
        self.minsize(520, 400)
        self.configure(bg=BG)

        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=26, pady=(24, 16))
        tk.Label(header, text="GAME SPOOFER", bg=BG, fg=TEXT,
                 font=("Segoe UI", 18, "bold")).pack(anchor="w")
        tk.Label(header, text="Launcher interface preview", bg=BG, fg=MUTED,
                 font=("Segoe UI", 10)).pack(anchor="w", pady=(4, 0))

        panel = tk.Frame(self, bg=PANEL, highlightthickness=1,
                         highlightbackground="#2a3444")
        panel.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        tk.Label(panel, text="SYSTEM OVERVIEW", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=20, pady=(18, 12))

        for title, value in (
            ("Launcher status", "Ready"),
            ("Profile", "Default"),
            ("Interface mode", "Preview"),
        ):
            row = tk.Frame(panel, bg=PANEL)
            row.pack(fill="x", padx=20, pady=6)
            tk.Label(row, text=title, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 10)).pack(side="left")
            tk.Label(row, text=value, bg=PANEL, fg=TEXT,
                     font=("Segoe UI", 10, "bold")).pack(side="right")

        tk.Label(
            panel,
            text="This is a visual mockup. It does not modify HWID,\nWindows settings, hardware identifiers, or game files.",
            bg=PANEL, fg=MUTED, justify="left", font=("Segoe UI", 9),
        ).pack(anchor="w", padx=20, pady=(22, 8))

        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=26, pady=(0, 22))
        tk.Button(
            footer, text="Open preview", command=self.show_preview,
            bg=ACCENT, fg="#0b1422", activebackground="#8bbcff",
            relief="flat", padx=18, pady=9,
            font=("Segoe UI", 10, "bold"),
        ).pack(side="right")
        tk.Label(footer, text="Build 1.0.0", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", pady=10)

    def show_preview(self):
        messagebox.showinfo(
            "Preview",
            "The interface preview is working. No system identifiers or settings were changed.",
        )


if __name__ == "__main__":
    Launcher().mainloop()
