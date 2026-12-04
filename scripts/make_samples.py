"""
Build data/sample/aml_trans_sample.csv from the full IBM AML transactions file.

Keeps every transaction where either side (from or to) is an account in
data/sample/aml_accounts_sample.csv, so joins between the two samples stay
valid. Rows are copied verbatim, so the sample has the same format as the raw
file (including its duplicate "Account" header).

Accounts are matched on (bank id, account number). The transactions file
zero-pads bank codes ("010") while the accounts file does not ("10"), so bank
ids are compared as integers.

Usage (PowerShell):
    python scripts/make_samples.py
    python scripts/make_samples.py --trans data/raw/HI-Small_Trans.csv
"""

from __future__ import annotations

import argparse
import csv

DEFAULT_ACCOUNTS = "data/sample/aml_accounts_sample.csv"
DEFAULT_TRANS = "data/raw/HI-Small_Trans.csv"
DEFAULT_OUT = "data/sample/aml_trans_sample.csv"

# Column positions in the transactions file
FROM_BANK, FROM_ACCT, TO_BANK, TO_ACCT, IS_LAUNDERING = 1, 2, 3, 4, 10


def load_account_keys(path: str) -> set[tuple[int, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return {(int(r["Bank ID"]), r["Account Number"].strip()) for r in csv.DictReader(f)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--accounts", default=DEFAULT_ACCOUNTS)
    parser.add_argument("--trans", default=DEFAULT_TRANS)
    parser.add_argument("--out", default=DEFAULT_OUT)
    args = parser.parse_args()

    keys = load_account_keys(args.accounts)
    total = kept = laundering = 0

    with open(args.trans, newline="", encoding="utf-8") as src, open(args.out, "w", newline="", encoding="utf-8") as dst:
        reader, writer = csv.reader(src), csv.writer(dst, lineterminator="\n")
        writer.writerow(next(reader))
        for row in reader:
            total += 1
            if (int(row[FROM_BANK]), row[FROM_ACCT]) in keys or (int(row[TO_BANK]), row[TO_ACCT]) in keys:
                writer.writerow(row)
                kept += 1
                laundering += row[IS_LAUNDERING] == "1"

    print(f"Accounts in sample : {len(keys):,}")
    print(f"Transactions read  : {total:,}")
    print(f"Transactions kept  : {kept:,} ({kept / total:.2%})")
    print(f"  of which laundering: {laundering:,}")
    print(f"Written to {args.out}")


if __name__ == "__main__":
    main()
