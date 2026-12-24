"""Generate the fictional T06 examples in their two bank-specific formats."""

import csv
from pathlib import Path

from openpyxl import Workbook

from meridian.demo.fixtures import BANKS

ROOT = Path(__file__).resolve().parents[1] / "samples" / "intake"


def main() -> None:
    for bank in BANKS.values():
        alder = bank.key == "bank-a"
        directory = ROOT / ("alder" if alder else "birch")
        directory.mkdir(parents=True, exist_ok=True)

        def write(name: str, columns: tuple[str, ...], rows: list[list[str]]) -> None:
            if alder:
                with (directory / (name + ".csv")).open("w", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(columns)
                    writer.writerows(rows)
            else:
                workbook = Workbook()
                sheet = workbook.active
                assert sheet is not None
                sheet.append(columns)
                for row in rows:
                    sheet.append(row)
                workbook.save(directory / (name + ".xlsx"))

        label = "Alder" if alder else "Birch"
        write(
            "customers",
            ("customerNumber", "display_label", "riskGrade")
            if alder
            else ("client_ref", "display_label", "kyc_band"),
            [
                ["CUSTOMER-2001", label + " Imported Customer", "LOW"],
                ["CUSTOMER-2002", label + " Imported Counterparty", "LOW"],
            ],
        )
        write(
            "accounts",
            ("accountNumber", "ownerRef", "accountState", "product")
            if alder
            else ("acct_ref", "owner_id", "acct_state", "acct_kind"),
            [
                ["ACCOUNT-2001", "CUSTOMER-2001", "active", "CHECKING"],
                ["ACCOUNT-2002", "CUSTOMER-2002", "active", "CHECKING"],
            ],
        )
        write(
            "transactions",
            (
                "paymentRef",
                "payerAccount",
                "payeeAccount",
                "paymentValue",
                "paymentCurrency",
                "paymentTime",
                "paymentKind",
                "payeeRef",
            )
            if alder
            else (
                "transfer_ref",
                "debit_acct",
                "credit_acct",
                "gross_amt",
                "ccy_code",
                "booked_at",
                "txn_kind",
                "counterparty_ref",
            ),
            [
                [
                    "TX-2000",
                    "ACCOUNT-2001",
                    "ACCOUNT-2002",
                    str(bank.historical_amount),
                    bank.currency,
                    "2026-06-01T12:00:00Z",
                    "TRANSFER",
                    "SUPPLIER-2001",
                ],
                [
                    "TX-2001",
                    "ACCOUNT-2001",
                    "ACCOUNT-2002",
                    str(bank.amount),
                    bank.currency,
                    "2026-06-15T12:00:00Z",
                    "TRANSFER",
                    "SUPPLIER-2001",
                ],
                [
                    "TX-2002",
                    "ACCOUNT-2001",
                    "ACCOUNT-UNKNOWN",
                    "10.25",
                    bank.currency,
                    "2026-06-16T12:00:00Z",
                    "TRANSFER",
                    "EXTERNAL-UNKNOWN",
                ],
            ],
        )
        alert_columns = (
            (
                "alertNumber",
                "customerNumber",
                "paymentRef",
                "alertCode",
                "alertReason",
                "alertTime",
            )
            if alder
            else (
                "case_ref",
                "client_ref",
                "transfer_ref",
                "rule_code",
                "reason_text",
                "raised_time",
            )
        )
        alert_rows = [
            [
                "ALERT-1001",
                "CUSTOMER-1001",
                "TX-1001",
                "large_transaction",
                "Large transfer",
                "2026-06-15T13:00:00Z",
            ],
            [
                "ALERT-2001",
                "CUSTOMER-2001",
                "TX-2001",
                "large_transaction",
                "Large transfer",
                "2026-06-15T13:00:00Z",
            ],
            [
                "ALERT-2002",
                "CUSTOMER-2001",
                "TX-MISSING",
                "large_transaction",
                "Supporting transaction unavailable",
                "2026-06-16T13:00:00Z",
            ],
        ]
        write("alerts", alert_columns, alert_rows)
        write(
            "alerts-changed",
            (*alert_columns, "local_memo"),
            [row + ["Local review"] for row in alert_rows],
        )


if __name__ == "__main__":
    main()
