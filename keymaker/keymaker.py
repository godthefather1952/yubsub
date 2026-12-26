"""YUBSUB Key Maker: turns the owner's Excel sheet into personal unlock keys.

A private tool for the owner. It works offline and is never given to customers.

The sheet needs a column headed Email and one headed Ends. Ends is the word
lifetime or a date. A person whose Ends is empty gets no key, so nobody is
included by accident. Other columns are kept and ignored. The sheet itself is
never changed: a copy is saved with a "YUBSUB key" column added.

The same private key, email and end date always make the same key. The owner can
therefore use two computers, or run a sheet twice, without anything getting out
of step. The private key never leaves the computer unless the owner copies it.
"""
import base64
import csv
import hashlib
import hmac
import os
import re
import subprocess
import sys
from collections import namedtuple
from datetime import date, datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trial  # noqa: E402  The app's own key format.

FOLDER = Path.home() / "YUBSUB unlock keys"
BACKUP_NAME = "YUBSUB private key - KEEP SECRET.txt"
KEY_COLUMN = "YUBSUB key"
LAST_DAY = date(2099, 12, 31)
HEADINGS = {"email": ("email", "e-mail", "email address", "e-mail address", "customer email"),
            "ends": ("ends", "end", "end date", "ends on")}

Row = namedtuple("Row", "number email ends")        # ends is a date, or None for life.
Sheet = namedtuple("Sheet", "rows blank ended book name header key_column")


class Problem(Exception):
    """Something the owner can fix. The message is shown as it is."""


# The private key.

def private_key_path():
    return FOLDER / "private-key.txt"


def _parse_private(text):
    try:
        raw = base64.b64decode(text.strip(), validate=True)
        if len(raw) == 32:
            return Ed25519PrivateKey.from_private_bytes(raw)
    except ValueError:
        pass
    raise Problem("That file is not a YUBSUB private key.")


def load_private():
    path = private_key_path()
    return _parse_private(path.read_text(encoding="utf-8")) if path.is_file() else None


def _raw(key):
    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())


def _write_private(path, key, replace):
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if replace else os.O_EXCL)
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as out:
        out.write(base64.b64encode(_raw(key)).decode() + "\n")


def create_private():
    """Only ever called when this computer has none, and never replaces one."""
    key = Ed25519PrivateKey.generate()
    _write_private(private_key_path(), key, replace=False)
    return key


def import_private(path):
    try:
        key = _parse_private(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        raise Problem("That file is not a YUBSUB private key.") from None
    _write_private(private_key_path(), key, replace=False)
    return key


def app_code(key):
    """The public half. It goes into the app and is safe to share."""
    return base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def make_key(key, email, ends):
    days = (ends - trial.FIRST_DAY).days if ends else 0
    person = days.to_bytes(trial.DATE_BYTES, "big") + email.encode("ascii")
    identity = hmac.new(_raw(key), b"YUBSUB-KEY-ID\n" + person, hashlib.sha256).digest()
    signed = identity[:trial.ID_BYTES] + person
    raw = signed + key.sign(trial.CONTEXT + signed)
    return trial.PREFIX + "-" + base64.b32encode(raw).decode().rstrip("=")


# The sheet.

def _email(value):
    email = str(value).strip().lower()
    if len(email) <= 254 and re.fullmatch(
            r"[a-z0-9][a-z0-9._%+'-]*@[a-z0-9.-]+\.[a-z0-9-]{2,}", email):
        return email
    return None


def _ends(value):
    """A date, None for life, or False when it can't be understood."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().lower()
    if text in ("lifetime", "life time", "life"):
        return None
    for form in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            pass
    return False


def _open(path, values):
    from openpyxl import Workbook, load_workbook
    path = Path(path)
    if path.suffix.lower() == ".csv":
        book = Workbook()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = path.read_text(encoding="cp1252")
        for row in csv.reader(text.splitlines()):
            book.active.append(row)
            for cell in book.active[book.active.max_row]:
                cell.data_type = "s" if cell.value is not None else "n"   # Never a formula.
        return book
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise Problem("Choose an Excel file ending in .xlsx, or a .csv file.")
    try:
        return load_workbook(path, data_only=values, keep_vba=path.suffix.lower() == ".xlsm")
    except PermissionError:
        raise Problem("That file is open in another program. Close it and try again.") from None
    except Exception:
        raise Problem("That Excel file could not be opened. Save it again in Excel and retry.") from None


def _find_header(sheet):
    for cells in sheet.iter_rows(min_row=1, max_row=min(20, sheet.max_row)):
        found = {}
        for cell in cells:
            name = str(cell.value or "").strip().lower()
            for wanted, names in HEADINGS.items():
                if name in names:
                    found.setdefault(wanted, cell.column)
            if name == KEY_COLUMN.lower():
                found.setdefault("key", cell.column)
        if {"email", "ends"} <= set(found):
            return cells[0].row, found
    return None


def read_sheet(path, today=None):
    """Everyone who should get a key. Raises Problem listing every bad row."""
    today = today or date.today()
    book = _open(path, values=True)
    for sheet in book.worksheets:
        header = _find_header(sheet)
        if header:
            break
    else:
        raise Problem("The sheet needs a column headed Email and one headed Ends.")
    top, columns = header
    rows, problems, seen, blank, ended = [], [], {}, 0, 0
    for number in range(top + 1, sheet.max_row + 1):
        given = sheet.cell(number, columns["email"]).value
        length = sheet.cell(number, columns["ends"]).value
        if length is None or not str(length).strip():
            blank += bool(given is not None and str(given).strip())
            continue
        email, ends = _email(given or ""), _ends(length)
        if not email:
            problems.append(f"Row {number}: {given or 'the email'} is not a full email address.")
        elif ends is False or ends and ends > LAST_DAY:
            problems.append(f"Row {number}: Ends must be lifetime or a date, not {length}.")
        elif seen.setdefault(email, ends) != ends:
            problems.append(f"Row {number}: {email} is listed twice with different end dates.")
        elif ends and ends < today:
            ended += 1
        else:
            rows.append(Row(number, email, ends))
    if problems:
        more = len(problems) - 8
        raise Problem("Fix these rows and choose the file again. No keys were made.\n\n"
                      + "\n".join(problems[:8]) + (f"\nand {more} more" if more > 0 else ""))
    return Sheet(rows, blank, ended, Path(path), sheet.title, top, columns.get("key"))


def _free_name(source):
    stem = re.sub(r" with keys( \d+)?$", "", source.stem)
    suffix = ".xlsm" if source.suffix.lower() == ".xlsm" else ".xlsx"
    number = 1
    while True:
        path = source.with_name(stem + " with keys" + (f" {number}" if number > 1 else "") + suffix)
        if not path.exists():
            return path
        number += 1


def save_keys(key, sheet):
    """Save a copy of the sheet with everyone's key. Returns its path."""
    from openpyxl.styles import Font
    if not sheet.rows:
        raise Problem("Nobody in that sheet has an end date or the word lifetime under Ends.")
    book = _open(sheet.book, values=False)
    page = book[sheet.name]
    column = sheet.key_column or page.max_column + 1
    title = page.cell(sheet.header, column, KEY_COLUMN)
    title.font = Font(bold=True)
    for number in range(sheet.header + 1, page.max_row + 1):
        page.cell(number, column).value = None      # An old key never stays beside a new date.
    for row in sheet.rows:
        page.cell(row.number, column).value = make_key(key, row.email, row.ends)
    page.column_dimensions[page.cell(1, column).column_letter].width = 60
    path = _free_name(sheet.book)
    try:
        book.save(path)
    except OSError:
        raise Problem("The new file could not be saved in that folder. "
                      "Move your sheet to your Documents folder and try again.") from None
    return path


def count(number, one, many):
    return f"{number} {one if number == 1 else many}"


def summary(sheet):
    life = sum(row.ends is None for row in sheet.rows)
    lines = [f"{count(len(sheet.rows), 'person', 'people')} will get a key: "
             f"{life} for life, {len(sheet.rows) - life} until a date."]
    if sheet.blank:
        lines.append(f"{count(sheet.blank, 'person has', 'people have')} nothing under Ends, so no key.")
    if sheet.ended:
        lines.append(f"{count(sheet.ended, 'person', 'people')} skipped because the date has passed.")
    return "\n".join(lines)


# The window.

INK, PANEL, LINE, WHITE, SOFT, YELLOW = (
    "#0b0c0e", "#16181b", "#505053", "#f4f3ee", "#b9b8b2", "#fbe052")


def show(path):
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])


def build_window():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("YUBSUB Key Maker")
    root.configure(bg=INK, padx=26, pady=22)
    root.minsize(560, 0)
    root.resizable(False, False)
    style = ttk.Style(root)
    style.theme_use("clam")     # The same look on Windows and Mac.
    family = "Segoe UI" if sys.platform == "win32" else "Helvetica Neue" \
        if sys.platform == "darwin" else "DejaVu Sans"
    big = 1 if sys.platform != "darwin" else 1.3    # Mac points are smaller.

    def font(size, weight="normal"):
        return family, round(size * big), weight

    style.configure("TFrame", background=INK)
    style.configure("Card.TFrame", background=PANEL)
    for name, fg in (("White", WHITE), ("Soft", SOFT), ("Yellow", YELLOW)):
        style.configure(name + ".TLabel", background=PANEL, foreground=fg, font=font(10))
    style.configure("Head.TLabel", background=PANEL, foreground=WHITE, font=font(12, "bold"))
    style.configure("Title.TLabel", background=INK, foreground=WHITE, font=font(18, "bold"))
    style.configure("Under.TLabel", background=INK, foreground=SOFT, font=font(10))
    for name, bg, fg, over in (("Main", YELLOW, "#171717", "#ffec7a"), ("Plain", "#26282b", WHITE, "#373a3e")):
        style.configure(name + ".TButton", background=bg, foreground=fg, font=font(10, "bold"),
                        padding=(14, 9), borderwidth=0, focuscolor=fg, relief="flat")
        style.map(name + ".TButton", background=[("disabled", "#2a2b2d"), ("active", over)],
                  foreground=[("disabled", "#77787a")])

    ttk.Label(root, text="YUBSUB Key Maker", style="Title.TLabel").pack(anchor="w")
    ttk.Label(root, text="Makes keys for people you choose. Works offline.",
              style="Under.TLabel").pack(anchor="w", pady=(2, 16))
    body = ttk.Frame(root)
    body.pack(fill="both", expand=True)

    def card(title, text):
        frame = ttk.Frame(body, style="Card.TFrame", padding=20)
        frame.pack(fill="x", pady=(0, 14))
        ttk.Label(frame, text=title, style="Head.TLabel").pack(anchor="w")
        label = ttk.Label(frame, text=text, style="Soft.TLabel", wraplength=490, justify="left")
        label.pack(anchor="w", pady=(6, 14))
        row = ttk.Frame(frame, style="Card.TFrame")
        row.pack(anchor="w")
        return frame, label, row

    def button(parent, text, command, main=False):
        made = ttk.Button(parent, text=text, command=command,
                          style="Main.TButton" if main else "Plain.TButton")
        made.pack(side="left", padx=(0, 10))
        return made

    def guarded(action):
        try:
            return action()
        except Problem as problem:
            messagebox.showwarning("YUBSUB Key Maker", str(problem), parent=root)
        except OSError as error:
            messagebox.showerror("YUBSUB Key Maker", f"That didn't work: {error.strerror}", parent=root)

    def clear():
        for child in body.winfo_children():
            child.destroy()

    def first_time():
        clear()
        _, _, row = card("Is this your first computer?",
                         "This makes your private key, the secret that lets you create keys. "
                         "Do this once, on one computer only.")
        button(row, "Make my private key", lambda: guarded(create_private) and ready(), main=True)
        _, _, row = card("Already set up on another computer?",
                         "Use the backup file you saved there, so both computers make the same keys.")

        def bring():
            path = filedialog.askopenfilename(parent=root, title="Choose your private key backup",
                                              filetypes=[("Text file", "*.txt"), ("All files", "*.*")])
            if path and guarded(lambda: import_private(path)):
                ready()
        button(row, "Choose backup file", bring)

    def ready():
        clear()
        key = guarded(load_private)
        if not key:
            _, _, row = card("Your private key can't be read", f"The file is {private_key_path()}. "
                             "Replace it with your backup, then open the Key Maker again.")
            return
        chosen = {}
        _, note, row = card("Make keys", "Choose your Excel file. It needs a column headed Email and one "
                            "headed Ends. Under Ends, put lifetime or a date for each person who "
                            "gets a key. Leave it empty for everyone else.")

        def choose():
            path = filedialog.askopenfilename(parent=root, title="Choose your customer list",
                                              filetypes=[("Excel or CSV", "*.xlsx *.xlsm *.csv"),
                                                         ("All files", "*.*")])
            if path:
                pick(path)

        def pick(path):
            chosen.clear()
            make.state(["disabled"])
            sheet = guarded(lambda: read_sheet(path))
            if sheet:
                note.configure(text=f"{sheet.book.name}\n\n{summary(sheet)}", style="White.TLabel")
                if sheet.rows:
                    chosen["sheet"] = sheet
                    make.state(["!disabled"])

        def run():
            saved = guarded(lambda: save_keys(key, read_sheet(chosen["sheet"].book)))
            if saved:
                note.configure(text=f"Done. The keys are in:\n{saved.name}\n\n"
                               "Your original file was not changed.", style="Yellow.TLabel")
                make.state(["disabled"])
                show(saved)
        button(row, "Choose Excel file", choose)
        make = button(row, "Make keys", run, main=True)
        make.state(["disabled"])

        _, copied, row = card("Your private key",
                              "It is on this computer. Save a backup on a USB drive, and use that file to "
                              "set up your other computer. Never email it or put it in a chat.")

        def backup():
            path = filedialog.asksaveasfilename(parent=root, title="Save a backup",
                                                initialfile=BACKUP_NAME, defaultextension=".txt")
            if path:
                guarded(lambda: _write_private(Path(path), key, replace=True))
                if Path(path).is_file():
                    copied.configure(text="Backup saved. Keep that file secret and somewhere safe.")
        button(row, "Save a backup", backup)

        def copy():
            root.clipboard_clear()
            root.clipboard_append(app_code(key))
            copied.configure(text="App code copied. This one is safe to share: it goes into the YUBSUB "
                             "app so it accepts your keys.")
        button(row, "Copy app code", copy)
        root.pick = pick            # Used by the tests.

    (ready if private_key_path().is_file() else first_time)()
    root.first_time, root.ready = first_time, ready
    return root


def smoke_test():
    """Packaged-app check: the window opens and a sheet really gets a key."""
    global FOLDER
    import tempfile

    from openpyxl import Workbook, load_workbook
    with tempfile.TemporaryDirectory() as folder:
        FOLDER = Path(folder) / "keys"
        window = build_window()
        window.update()
        key = create_private()
        window.ready()
        window.update()
        window.destroy()
        book = Workbook()
        book.active.append(["Email", "Ends"])
        book.active.append(["kim@example.com", "lifetime"])
        book.save(Path(folder) / "people.xlsx")
        saved = save_keys(key, read_sheet(Path(folder) / "people.xlsx"))
        made = load_workbook(saved).active["C2"].value
        assert made == make_key(key, "kim@example.com", None)


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        smoke_test()
    else:
        build_window().mainloop()
