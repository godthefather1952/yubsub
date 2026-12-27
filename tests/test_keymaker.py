"""The owner's Key Maker: only people given an end date or lifetime get a key."""
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keymaker"))
import keymaker
import trial

TODAY = date(2026, 12, 26)


@pytest.fixture
def key(monkeypatch, tmp_path):
    monkeypatch.setattr(keymaker, "FOLDER", tmp_path / "keys")
    made = keymaker.create_private()
    monkeypatch.setattr(trial, "settings", lambda: {
        "unlock_public_key": keymaker.app_code(made), "revoked_keys": []})
    return made


def save(path, *rows, before=()):
    book = openpyxl.Workbook()
    for row in (*before, *rows):
        book.active.append(row)
    book.save(path)
    return path


def saved_rows(path):
    return list(openpyxl.load_workbook(path).active.iter_rows(values_only=True))


def test_only_people_with_something_under_ends_get_a_key(key, tmp_path):
    source = save(tmp_path / "people.xlsx", ["Name", "Email", "Ends", "Paid"],
                  ["Kim", " Kim@Example.com ", "Lifetime", 0], ["Sam", "sam@example.com", datetime(2027, 12, 31), 20],
                  ["Lee", "lee@example.com", "12/31/2027", 20], ["Joe", "joe@example.com", None, 20],
                  ["Ann", "ann@example.com", "  ", 0], ["Old", "old@example.com", datetime(2026, 1, 1), 0])
    original = source.read_bytes()
    sheet = keymaker.read_sheet(source, TODAY)
    assert (len(sheet.rows), sheet.blank, sheet.ended) == (3, 2, 1)
    path = keymaker.save_keys(key, sheet)
    assert path.name == "people with keys.xlsx" and source.read_bytes() == original
    header, *people = saved_rows(path)
    assert header == ("Name", "Email", "Ends", "Paid", "YUBSUB key")
    assert [bool(person[4]) for person in people] == [True, True, True, False, False, False]
    assert [trial.read_key(person[4])[1:] for person in people[:3]] == [
        ("kim@example.com", None), ("sam@example.com", date(2027, 12, 31)), ("lee@example.com", date(2027, 12, 31))]


def test_the_same_person_gets_the_same_key_on_both_computers(key, tmp_path, monkeypatch):
    backup = tmp_path / keymaker.BACKUP_NAME
    keymaker._write_private(backup, key, replace=True)
    monkeypatch.setattr(keymaker, "FOLDER", tmp_path / "second computer")
    assert keymaker.load_private() is None
    other = keymaker.import_private(backup)
    assert keymaker.app_code(other) == keymaker.app_code(key)
    first = keymaker.make_key(key, "kim@example.com", None)
    assert keymaker.make_key(other, "kim@example.com", None) == first
    assert keymaker.make_key(other, "kim@example.com", date(2027, 1, 1)) != first
    assert keymaker.make_key(other, "kin@example.com", None) != first


def test_running_the_finished_sheet_again_adds_only_new_people(key, tmp_path):
    source = save(tmp_path / "people.xlsx", ["Email", "Ends"], ["kim@example.com", "lifetime"])
    first = keymaker.save_keys(key, keymaker.read_sheet(source, TODAY))
    book = openpyxl.load_workbook(first)
    book.active.append(["new@example.com", "lifetime"])
    book.save(first)
    second = keymaker.save_keys(key, keymaker.read_sheet(first, TODAY))
    assert second.name == "people with keys 2.xlsx"
    rows = saved_rows(second)
    assert rows[1] == saved_rows(first)[1] and trial.read_key(rows[2][2]).email == "new@example.com"
    # Taking someone's end date away also takes the key off the sheet.
    book.active["B2"] = None
    book.save(first)
    third = keymaker.save_keys(key, keymaker.read_sheet(first, TODAY))
    assert saved_rows(third)[1] == ("kim@example.com", None, None)


def test_every_bad_row_is_named_and_nothing_is_made(key, tmp_path):
    source = save(tmp_path / "people.xlsx", ["Email", "Ends"], ["ok@example.com", "lifetime"],
                  ["not an email", "lifetime"], ["a@example.com", "forever"], [None, "lifetime"],
                  ["b@example.com", "lifetime"], ["b@example.com", datetime(2028, 1, 1)],
                  ["c@example.com", datetime(2150, 1, 1)], ["d@example.com", 12])
    with pytest.raises(keymaker.Problem) as problem:
        keymaker.read_sheet(source, TODAY)
    text = str(problem.value)
    assert [n for n in range(1, 10) if f"Row {n}:" in text] == [3, 4, 5, 7, 8, 9]
    assert list(tmp_path.glob("*with keys*")) == []


def test_headings_may_be_lower_down_and_formulas_survive(key, tmp_path):
    source = save(tmp_path / "people.xlsx", ["E-mail", "Total", "End date"], ["kim@example.com", "=1+1", "lifetime"],
                  before=(["My customers"], []))
    path = keymaker.save_keys(key, keymaker.read_sheet(source, TODAY))
    rows = saved_rows(path)
    assert rows[2][3] == "YUBSUB key" and rows[3][1] == "=1+1" and trial.read_key(rows[3][3])


def test_csv_files_work_and_other_files_are_explained(key, tmp_path):
    source = tmp_path / "people.csv"
    source.write_text("Email,Ends,Note\nkim@example.com,lifetime,=HYPERLINK(1)\nsam@example.com,,\n")
    path = keymaker.save_keys(key, keymaker.read_sheet(source, TODAY))
    page = openpyxl.load_workbook(path).active
    assert path.suffix == ".xlsx" and page["C2"].data_type == "s" and page["D2"].value and not page["D3"].value
    broken = tmp_path / "broken.xlsx"
    broken.write_text("not excel")
    headless = save(tmp_path / "headless.xlsx", ["kim@example.com", "lifetime"])
    for bad in (broken, headless, tmp_path / "people.numbers"):
        with pytest.raises(keymaker.Problem):
            keymaker.read_sheet(bad, TODAY)
    empty = save(tmp_path / "empty.xlsx", ["Email", "Ends"], ["kim@example.com", None])
    with pytest.raises(keymaker.Problem):
        keymaker.save_keys(key, keymaker.read_sheet(empty, TODAY))


def test_a_private_key_is_never_replaced_or_accepted_when_damaged(key, tmp_path, monkeypatch):
    before = keymaker.private_key_path().read_text()
    with pytest.raises(FileExistsError):
        keymaker.create_private()
    assert keymaker.private_key_path().read_text() == before
    if os.name == "posix":
        assert keymaker.private_key_path().stat().st_mode & 0o077 == 0
    monkeypatch.setattr(keymaker, "FOLDER", tmp_path / "other")
    wrong = tmp_path / "wrong.txt"
    for text in ("hello", "", keymaker.app_code(key)[:20]):
        wrong.write_text(text)
        with pytest.raises(keymaker.Problem):
            keymaker.import_private(wrong)
        assert keymaker.load_private() is None
