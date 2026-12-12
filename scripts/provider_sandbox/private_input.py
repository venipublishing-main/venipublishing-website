"""Transient Windows credential entry for the local operator."""
import sys

from scripts.provider_test.contracts import ContractError, require


class EntryCancelled(ContractError):
    """The operator left credential entry before an attempt was reserved."""


def prompt(title, instruction, error=""):
    require(sys.stdin.isatty() and sys.stderr.isatty(), "private terminal required")
    import tkinter as tk
    from tkinter import ttk

    class PrivateWindow(tk.Tk):
        def readprofile(self, *args):
            # Do not load optional user Tcl/Python startup files in a credential prompt.
            pass

        def report_callback_exception(self, *args):
            self.destroy()

    window = PrivateWindow()
    window.title("Veni | Local test checkout")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=20)
    panel.grid()
    ttk.Label(panel, text=title, font=("Segoe UI", 12, "bold")).grid(
        row=0, columnspan=2, sticky="w"
    )
    ttk.Label(panel, text=instruction, wraplength=470).grid(
        row=1, columnspan=2, sticky="w", pady=(6, 12)
    )
    if error:
        ttk.Label(panel, text=error, wraplength=470, foreground="#982123").grid(
            row=2, columnspan=2, sticky="w", pady=(0, 10)
        )
    entry = ttk.Entry(panel, width=48, show="*", exportselection=False)
    entry.grid(row=3, column=0, sticky="ew", padx=(0, 8))
    for event in ("<<Copy>>", "<<Cut>>"):
        entry.bind(event, lambda event: "break")

    def paste():
        entry.delete(0, "end")
        entry.event_generate("<<Paste>>")
        entry.focus_set()

    values = []

    def submit(event=None):
        values.append(entry.get())
        entry.delete(0, "end")
        window.destroy()

    ttk.Button(panel, text="Paste", command=paste).grid(row=3, column=1)
    actions = ttk.Frame(panel)
    actions.grid(row=4, columnspan=2, sticky="e", pady=(16, 0))
    ttk.Button(actions, text="Cancel", command=window.destroy).grid(row=0, column=0)
    ttk.Button(actions, text="Check entry", command=submit).grid(
        row=0, column=1, padx=(8, 0)
    )
    window.bind("<Escape>", lambda event: window.destroy())
    window.bind("<Return>", submit)
    window.after_idle(entry.focus_set)
    window.mainloop()
    if not values:
        raise EntryCancelled("credential entry cancelled")
    return values.pop()
