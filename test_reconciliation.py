"""Regression checks for the transaction grain, source totals, and export."""
import csv
from decimal import Decimal
from html.parser import HTMLParser
import io
from pathlib import Path
import tempfile
import unittest
from urllib.parse import unquote

from run import HERE, export_csv, make_dashboard, read_extract, reconcile


class ResultsInspector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.kinds = []
        self.csv = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "tr" and "data-kind" in values:
            self.kinds.append(values["data-kind"])
        if tag == "a" and values.get("download") == "reconciliation.csv":
            self.csv = unquote(values["href"].split(",", 1)[1])


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.ledger = read_extract(HERE / "ledger.csv")
        self.bank = read_extract(HERE / "bank.csv")
        self.rows = reconcile(self.ledger, self.bank)

    def test_full_reconciliation_against_separate_reference_totals(self):
        # Derive expected amounts directly from each extract, independently of the SQL.
        expected_ids = {ref for ref, _, _ in self.ledger + self.bank}
        self.assertEqual(len(self.rows), len(expected_ids))
        self.assertEqual({r["reference"] for r in self.rows}, expected_ids)
        for row in self.rows:
            left = [c for ref, _, c in self.ledger if ref == row["reference"]]
            right = [c for ref, _, c in self.bank if ref == row["reference"]]
            actual = (row["ledger_rows"], row["bank_rows"], row["ledger_cents"], row["bank_cents"])
            self.assertEqual(actual, (len(left), len(right), sum(left), sum(right)))
            self.assertEqual(row["difference_cents"], sum(left) - sum(right))
        self.assertEqual(sum(r["ledger_cents"] for r in self.rows), sum(c for _, _, c in self.ledger))
        self.assertEqual(sum(r["bank_cents"] for r in self.rows), sum(c for _, _, c in self.bank))

    def test_six_expected_exception_references_and_totals(self):
        flagged = {r["reference"]: r["status"] for r in self.rows if r["status"] != "Matched"}
        self.assertEqual(flagged, {"R-1016": "Amount mismatch", "R-1017": "Ledger only",
                                  "R-1018": "Bank only", "R-1019": "Repeated reference",
                                  "R-1020": "Repeated reference", "R-1021": "Repeated reference"})
        self.assertEqual(len(self.rows), 21)
        self.assertEqual(sum(r["difference_cents"] for r in self.rows), -8000)
        self.assertEqual(sum(abs(r["difference_cents"]) for r in self.rows), 242000)

    def test_fixing_one_amount_changes_only_that_reference(self):
        corrected = [(ref, day, 214000 if ref == "R-1016" else cents) for ref, day, cents in self.bank]
        old = {r["reference"]: r for r in self.rows}
        new = {r["reference"]: r for r in reconcile(self.ledger, corrected)}
        self.assertEqual([ref for ref in old if old[ref] != new[ref]], ["R-1016"])
        self.assertEqual(new["R-1016"]["status"], "Matched")
        self.assertEqual(sum(r["status"] != "Matched" for r in new.values()), 5)
        self.assertEqual(sum(r["difference_cents"] for r in new.values()), -22000)

    def test_repeats_on_both_sides_never_multiply_amounts(self):
        left = [("X", "2026-11-01", 3500), ("X", "2026-11-02", 6500)]
        right = [("X", "2026-11-01", 5000), ("X", "2026-11-02", 5000)]
        row, = reconcile(left, right)
        self.assertEqual((row["ledger_cents"], row["bank_cents"], row["status"]),
                         (10000, 10000, "Repeated reference"))

    def test_empty_extracts_and_zero_value_one_sided_records(self):
        self.assertEqual(reconcile([], []), [])
        zero = [("Z", "2026-11-01", 0)]
        self.assertEqual(reconcile([], zero)[0]["status"], "Bank only")
        self.assertEqual(reconcile(zero, [])[0]["status"], "Ledger only")
        self.assertIn("No transactions", make_dashboard([], [], [], export_csv([])))

    def test_invalid_incoming_data_fails_with_row_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "invalid.csv"
            for data in ["A,2026-11-01,1.012", "B,2026-13-23,2.00", ",2026-11-01,1.20"]:
                path.write_text("reference,posted_on,amount_mxn\n" + data, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "row 2"):
                    read_extract(path)

    def test_embedded_download_matches_csv_and_queue(self):
        text = export_csv(self.rows)
        parser = ResultsInspector()
        parser.feed(make_dashboard(self.rows, self.ledger, self.bank, text))
        self.assertEqual(parser.csv, text)
        self.assertEqual(parser.kinds.count("exception"), 6)
        self.assertEqual(parser.kinds.count("matched"), 15)
        exported = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(exported), 21)
        self.assertEqual(sum(Decimal(r["difference_mxn"]) for r in exported), Decimal("-80.00"))


if __name__ == "__main__":
    unittest.main()
