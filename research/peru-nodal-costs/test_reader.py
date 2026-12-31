"""Offline tests. All reports are generated in memory."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock
from zipfile import ZipFile

from openpyxl import Workbook

from reader import (
    LIMA,
    LONG_HEADER,
    SHEETS,
    STEP,
    TABLE_HEADER,
    cost,
    expected,
    index_slots,
    is_220,
    long_rows,
    read,
    start,
    unbox,
)
from sources import DAY, SOURCES, bulk, detail, fetch, form_for, process_ids

FIRST = datetime.combine(DAY, time())
BULK = bulk("sample", DAY, DAY)
INDEX = next(x for x in SOURCES if x.kind == "index")
DAILY = next(x for x in SOURCES if x.kind == "daily")
WIDE = replace(DAILY, kind="revised")
MEMBER = "CMg20261229/CMgCP2912.xlsx"


def workbook(book):
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def sample_book(as_text=True):
    book = Workbook()
    book.remove(book.active)
    for k, key in enumerate(SHEETS):
        sheet = book.create_sheet(key)
        sheet.append([])
        sheet.append([])
        sheet.append([None, "S/./MWh", "WIND 220", "SOLAR 220", "TOWN 138"])
        for i in range(48):
            t = FIRST + STEP * (i + 1)
            if i == 47:
                t -= timedelta(minutes=1)
            stamp = t.strftime("%Y-%m-%d %H:%M") if as_text else t
            sheet.append([None, stamp, [i, i + 1, -1][k], [3.5, 1, 2.5][k], None])
    return book


def archive(name, data):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        z.writestr("another.zip", b"unrelated")
        z.writestr(name, data)
    return stream.getvalue()


def listed(label, code):
    t = datetime.combine(DAY, time.fromisoformat(label), LIMA)
    return {
        "FechaProceso": label,
        "Cmgncorrelativo": code,
        "Cmgnfecha": f"/Date({int(t.timestamp()) * 1000})/",
        "Indicador": t.hour * 60 + t.minute,
    }


def table(label="00:30", header=TABLE_HEADER):
    columns = "".join(f"<th>{c}</th>" for c in header)
    row = [f"{DAY:%d/%m/%Y} {label}:00", "WEST 220", "13", "-14", "-1"]
    cells = "".join(f"<td>{v}</td>" for v in row)
    return (
        f'<table><tr><td>Other</td></tr></table><table id="tablaResultado">'
        f"<tr>{columns}</tr><tr>{cells}</tr></table>"
    ).encode()


class TimingTests(unittest.TestCase):
    def test_boundaries(self):
        slots = expected(DAY, DAY)
        self.assertEqual(len(slots), 48)
        self.assertEqual(start(FIRST + STEP, DAILY), slots[0])
        self.assertEqual(start(FIRST.replace(hour=23, minute=59), DAILY), slots[-1])
        self.assertEqual(slots[-1].isoformat(), "2026-12-29T23:30:00-05:00")
        self.assertEqual((slots[-1] + STEP).date(), DAY + timedelta(days=1))

    def test_no_ambiguous_midnight_or_wrong_day(self):
        for t in [
            FIRST,
            FIRST + timedelta(minutes=1),
            FIRST + timedelta(days=1, minutes=30),
            FIRST.replace(hour=23, minute=59, second=1),
            FIRST.replace(hour=1, tzinfo=LIMA),
        ]:
            with self.subTest(t=t), self.assertRaises(ValueError):
                start(t, DAILY)

    def test_index_uses_clock_and_local_date(self):
        records = [listed("23:59", 2), listed("00:30", 17), listed("01:00", 1)]
        data = json.dumps(records).encode()
        slots = expected(DAY, DAY)
        self.assertEqual(index_slots(data, INDEX), [slots[0], slots[1], slots[-1]])
        with TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "day-index.json").write_bytes(data)
            self.assertEqual(
                form_for(detail("00:30"), folder), {"correlativo": "17", "defecto": ""}
            )

    def test_reject_conflicting_process_fields(self):
        for patch in [
            {"Indicador": 0},
            {"FechaProceso": "02:00"},
            {"Cmgnfecha": "missing"},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                index_slots(
                    json.dumps([{**listed("00:30", 3), **patch}]).encode(), INDEX
                )

    def test_ambiguous_index(self):
        for second in [listed("00:30", 2), listed("01:00", 1), listed("02:00", -1)]:
            with self.subTest(second=second), self.assertRaises(ValueError):
                process_ids(json.dumps([listed("00:30", 1), second]).encode())


class InputTests(unittest.TestCase):
    def test_voltage_from_display_label(self):
        for name in ("ZONE 220", "ZONE220", "NORTE2 220"):
            self.assertTrue(is_220(name))
        for name in ("ZONE 1220", "ZONE 22.220", "NORTH 138", "X 220 500", "220"):
            self.assertFalse(is_220(name))

    def test_bulk_keeps_repeats_and_negative_totals(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "COSTOMARGINAL"
        for _ in range(4):
            sheet.append([])
        sheet.append([None, *LONG_HEADER])
        for code, name, total in [
            ("Z", " NORTH220 ", -2),
            ("Z", "NORTH220", 7),
            ("X220", "SOUTH 138", 99),
        ]:
            sheet.append([None, "29/12/2026 00:30", code, name, 5, total - 5, total])
        result = read(workbook(book), BULK)
        self.assertEqual(list(result), [FIRST.replace(tzinfo=LIMA)])
        self.assertEqual([r.total for r in next(iter(result.values()))], [-2, 7])

    def test_reject_wrong_bulk_header(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "COSTOMARGINAL"
        sheet["B5"] = "Unexpected"
        with self.assertRaisesRegex(ValueError, "header"):
            read(workbook(book), BULK)

    def test_no_selected_costs(self):
        with self.assertRaisesRegex(ValueError, "No 220 kV"):
            long_rows([("29/12/2026 00:30", "S220", "S 60", 1, 1, 2)], BULK)

    def test_no_silent_imputation(self):
        for v in [None, "", True, "nan", float("inf"), "-inf", "12,345"]:
            with self.subTest(v=v), self.assertRaises((TypeError, ValueError)):
                cost("TEST", v, 1, 0)

    def test_rounded_components(self):
        self.assertEqual(cost("TEST", -0.5, 1.234567, -1.734568).total, -0.5)
        with self.assertRaisesRegex(ValueError, "disagree"):
            cost("TEST", 9, 12, -4)

    def test_detail(self):
        slot = next(iter(read(table("23:59"), detail("23:59")).values()))
        self.assertEqual(slot, [cost("WEST 220", -1, 13, -14)])

    def test_detail_rejects_different_process(self):
        with self.assertRaisesRegex(ValueError, "different process"):
            read(table("01:00"), detail("00:30"))

    def test_detail_rejects_units_and_truncation(self):
        for blob in [
            table(header=["Hora", "Barra", "Energy", "Cost", "USD"]),
            table()[:-8],
        ]:
            with self.assertRaises(ValueError):
                read(blob, detail("00:30"))

    def test_wide(self):
        panel = read(workbook(sample_book()), WIDE)
        self.assertEqual(list(panel), expected(DAY, DAY))
        self.assertEqual([row.total for row in panel[max(panel)]], [47, 3.5])

    def test_daily_accepts_typed_datetimes_and_footer(self):
        book = sample_book(False)
        for sheet in book:
            sheet["B53"] = "Nota:"
        panel = read(archive(MEMBER, workbook(book)), DAILY)
        self.assertEqual(list(panel), expected(DAY, DAY))

    def test_ignores_other_archives(self):
        with self.assertRaises(ValueError):
            unbox(archive("wrong/CMgCP2912.xlsx", b"not the listed workbook"))

    def test_misaligned_or_missing_component(self):
        for cell, replacement in [
            ("C3", "NEW 220"),
            ("B3", "USD/MWh"),
            ("B4", "2026-12-29 01:00"),
            ("D4", None),
        ]:
            with self.subTest(cell=cell), self.assertRaises((TypeError, ValueError)):
                book = sample_book()
                book["Cmg_Ener"][cell].value = replacement
                read(workbook(book), WIDE)

    def test_duplicate_column(self):
        book = sample_book()
        for sheet in book:
            sheet["D3"] = "WIND 220"
        with self.assertRaisesRegex(ValueError, "distinct"):
            read(workbook(book), WIDE)

    def test_duplicate_timestamp(self):
        book = sample_book()
        for sheet in book:
            sheet["B5"] = sheet["B4"].value
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            read(workbook(book), WIDE)

    def test_missing_slot(self):
        book = sample_book()
        for sheet in book:
            sheet.delete_rows(8)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            read(workbook(book), WIDE)


class FetchTests(unittest.TestCase):
    def test_do_not_overwrite_cache(self):
        with TemporaryDirectory() as d:
            folder = Path(d)
            (folder / BULK.name).write_bytes(b"cached")
            session = MagicMock()
            fetch(session, BULK, folder)
            session.request.assert_not_called()
            self.assertEqual((folder / BULK.name).read_bytes(), b"cached")

    def test_reject_redirect_and_wrong_payload(self):
        for status in [302, 200]:
            with self.subTest(status=status), TemporaryDirectory() as d:
                session = MagicMock()
                response = session.request.return_value
                response.status_code = status
                response.iter_content.return_value = [b"<!DOCTYPE html>"]
                with self.assertRaises(ValueError):
                    fetch(session, BULK, Path(d))
                self.assertEqual(list(Path(d).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
