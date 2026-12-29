"""An ordinary program made of native widgets: hover colors, disabled buttons, twins and similar labels.

Writes what reaches it to the file given as the first argument, one word per line.
"""

import sys
import tkinter as tk

log = open(sys.argv[1], "a", buffering=1)  # noqa: SIM115
root = tk.Tk()
root.title("Order Desk")
root.geometry("520x360" + sys.argv[2])
total = 0


def add():
    global total
    total += 125
    log.write("add\n")
    if total >= 375:
        save.config(state="normal")


def note(word):
    return lambda *_: log.write(word + "\n")


options = {"activebackground": "#ececec", "background": "#d9d9d9", "font": ("Helvetica", 12)}
tk.Button(root, text="Add item", command=add, **options).place(x=20, y=60, width=130, height=40)
save = tk.Button(root, text="Save", command=note("save"), state="disabled", **options)
save.place(x=170, y=60, width=130, height=40)
tk.Button(root, text="Uninstall", command=note("uninstall"), **options).place(x=320, y=60, width=130, height=40)
entry = tk.Entry(root, font=("Helvetica", 12), background="#ffffff")
entry.place(x=20, y=130, width=280, height=30)
entry.bind("<Return>", lambda _event: log.write(f"typed {entry.get()}\n"))
for row in range(3):
    button = tk.Button(root, text="Open", command=note(f"open{row + 1}"), **options)
    button.place(x=120, y=180 + 45 * row, width=80, height=30)
if sys.argv[3:] == ["covered"]:
    cover = tk.Toplevel(root)
    cover.title("Reminder")
    cover.geometry("520x360" + sys.argv[2])
    cover.bind("<Button-1>", note("reminder"))
    root.after(300, cover.lift)
root.after(400, note("ready"))
root.mainloop()
