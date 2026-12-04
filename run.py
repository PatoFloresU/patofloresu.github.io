"""Build the reference-level reconciliation and its offline dashboard."""
import argparse
import csv
from datetime import date
from decimal import Decimal
from html import escape
import io
from pathlib import Path
import re
import sqlite3
from string import Template
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
STATUSES = ("Repeated reference", "Ledger only", "Bank only", "Amount mismatch", "Matched")
PUBLIC_FIELDS = ("reference", "status", "ledger_rows", "bank_rows", "ledger_mxn", "bank_mxn", "difference_mxn")


def read_extract(path):
    records = []
    with path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["reference", "posted_on", "amount_mxn"]:
            raise ValueError(f"{path.name}: expected reference,posted_on,amount_mxn")
        for line, row in enumerate(reader, 2):
            ref = (row["reference"] or "").strip()
            value = (row["amount_mxn"] or "").strip()
            if None in row or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", ref):
                raise ValueError(f"{path.name}, row {line}: invalid reference or extra fields")
            try:
                posted = date.fromisoformat(row["posted_on"] or "").isoformat()
            except ValueError as exc:
                raise ValueError(f"{path.name}, row {line}: invalid ISO date") from exc
            if not re.fullmatch(r"[+-]?[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
                raise ValueError(f"{path.name}, row {line}: expected MXN with up to two decimal places")
            records.append((ref, posted, int(Decimal(value) * 100)))
    return records


def reconcile(ledger, bank):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        for name, records in (("ledger", ledger), ("bank", bank)):
            db.execute(f"CREATE TABLE {name} (reference TEXT, posted_on TEXT, amount_cents INTEGER)")
            db.executemany(f"INSERT INTO {name} VALUES (?, ?, ?)", records)
        return [dict(row) for row in db.execute((HERE / "reconcile.sql").read_text(encoding="utf-8"))]


def money(cents, grouping=False):
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    head = f"{whole:,}" if grouping else str(whole)
    return f"{sign}{head}.{fraction:02}"


def export_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(PUBLIC_FIELDS)
    for row in rows:
        writer.writerow([row["reference"], row["status"], row["ledger_rows"], row["bank_rows"],
                         money(row["ledger_cents"]), money(row["bank_cents"]), money(row["difference_cents"])])
    return out.getvalue()


def make_dashboard(rows, ledger, bank, csv_text):
    exceptions = [r for r in rows if r["status"] != "Matched"]
    net = sum(r["difference_cents"] for r in rows)
    gross = sum(abs(r["difference_cents"]) for r in rows)
    ledger_total = sum(r[2] for r in ledger)
    bank_total = sum(r[2] for r in bank)
    if ledger_total - bank_total != net:
        raise ValueError("The source totals do not reconcile to the reference-level differences.")
    timestamps = [r[1] for r in ledger + bank]
    period = f"{min(timestamps)} to {max(timestamps)}" if timestamps else "No transactions"
    def amount(cents):
        return money(cents, grouping=True)
    queue = []
    for r in rows:
        matched = r["status"] == "Matched"
        status = escape(r["status"])
        counts = f'{r["ledger_rows"]} / {r["bank_rows"]}'
        paired = "matched" if matched else "exception"
        queue.append(
            f'<tr data-kind="{paired}"><th scope="row">{escape(r["reference"])}</th>'
            f'<td><span class="status {paired}">{status}</span></td>'
            f'<td class="numeric">{counts}</td><td class="numeric">{amount(r["ledger_cents"])}</td>'
            f'<td class="numeric">{amount(r["bank_cents"])}</td><td class="numeric diff">{amount(r["difference_cents"])}</td></tr>'
        )
    categories = []
    for status in STATUSES[:-1]:
        subtotal = [r for r in exceptions if r["status"] == status]
        categories.append((status, len(subtotal), sum(abs(r["difference_cents"]) for r in subtotal)))
    composition = []
    largest = max((total for _, _, total in categories), default=0)
    for status, count, subtotal in sorted(categories, key=lambda entry: entry[2], reverse=True):
        pct = 100 * subtotal / largest if largest else 0
        composition.append(
            f'<li><span>{escape(status)} <small>({count})</small></span>'
            f'<span class="spark" aria-hidden="true"><i style="width:{pct:.2f}%"></i></span>'
            f'<strong>{amount(subtotal)}</strong></li>'
        )
    zero_gap = sum(r["difference_cents"] == 0 for r in exceptions)
    if zero_gap == 1:
        zero_note = "One flagged reference has equal totals on both sides."
    else:
        zero_note = f"{zero_gap} flagged references have equal totals on both sides."
    if exceptions:
        priority = exceptions[0]
        action = f'Check {escape(priority["reference"])} first. Its absolute difference is MXN {amount(abs(priority["difference_cents"]))}.'
    else:
        action = "All supplied references match on reference and amount."
    template = Template((HERE / "report_template.html").read_text(encoding="utf-8"))
    return template.substitute(
        period=period, exception_count=len(exceptions), key_count=len(rows), matched_count=len(rows) - len(exceptions),
        net=amount(net), gross=amount(gross), ledger_total=amount(ledger_total), bank_total=amount(bank_total),
        ledger_count=len(ledger), bank_count=len(bank), zero_note=zero_note, action=action,
        breakdown="".join(composition), queue="".join(queue), csv_uri=quote(csv_text, safe=""),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=HERE / "ledger.csv")
    parser.add_argument("--bank", type=Path, default=HERE / "bank.csv")
    parser.add_argument("--output-dir", type=Path, default=HERE)
    args = parser.parse_args()
    ledger, bank = read_extract(args.ledger), read_extract(args.bank)
    rows = reconcile(ledger, bank)
    csv_text = export_csv(rows)
    html = make_dashboard(rows, ledger, bank, csv_text)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "reconciliation.csv").write_bytes(csv_text.encode("utf-8"))
    (args.output_dir / "dashboard.html").write_text(html, encoding="utf-8")
    print(f'{len(rows)} references, {sum(r["status"] != "Matched" for r in rows)} exceptions.')


if __name__ == "__main__":
    main()
