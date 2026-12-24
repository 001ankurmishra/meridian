"""Configure both marked synthetic demo banks via their normal employee APIs."""

import argparse
import os

import httpx
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from meridian.demo.bank_api import mapping
from meridian.demo.directory import require_marked_databases
from meridian.demo.fixtures import BANKS
from meridian.identity.sessions import issue_session


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    admin = create_engine(
        make_url(os.environ["DATABASE_URL"]).set(database="meridian_demo_directory")
    )
    require_marked_databases(
        admin, ["meridian_demo_directory", *(b.database for b in BANKS.values())]
    )
    for bank, fixture in BANKS.items():
        with admin.begin() as conn:
            token = issue_session(conn, fixture.id(fixture.employees[0]))
        with httpx.Client(
            base_url=args.api, headers={"Authorization": "Bearer " + token}, timeout=35
        ) as client:

            def call(method: str, path: str, data: dict | None = None) -> dict:
                response = client.request(method, path, json=data)
                response.raise_for_status()
                return response.json()

            try:
                alder = bank == "bank-a"
                ids = {}
                for kind in ("customer", "account", "transaction"):
                    fields = mapping(bank, kind)
                    ids[kind] = call(
                        "POST",
                        "/integrations/templates",
                        {
                            "kind": kind,
                            "name": f"Packaged {bank} {kind} REST",
                            "headers": list(fields.values()),
                            "mapping": fields,
                        },
                    )["template_id"]
                config = {
                    "base_url": f"http://127.0.0.1:{8911 if alder else 8912}",
                    "enabled": True,
                    "auth": "bearer",
                    "endpoints": {
                        cap: {
                            "path": "/" + cap,
                            "reference_parameter": "number" if alder else "ref",
                            "records_field": "payments" if alder else "records_out",
                            "template_id": ids[
                                "transaction" if cap == "history" else cap
                            ],
                        }
                        for cap in ("customer", "account", "transaction", "history")
                    },
                }
                saved = call("GET", "/integrations/connector")
                if (
                    not saved
                    or saved["configuration"] != config
                    or not saved["has_secret"]
                    or not call(
                        "POST",
                        "/integrations/connector/test",
                        {"capability": "transaction", "reference": "TX-1001"},
                    )["connected"]
                ):
                    call(
                        "POST",
                        "/integrations/connector",
                        {
                            "configuration": config,
                            "secret": os.environ[
                                "MERIDIAN_DEMO_A_API_TOKEN"
                                if alder
                                else "MERIDIAN_DEMO_B_API_TOKEN"
                            ],
                        },
                    )
                assert call(
                    "POST",
                    "/integrations/connector/test",
                    {"capability": "transaction", "reference": "TX-1001"},
                )["connected"]
                current = call("GET", "/settings")["active"]["parameters"]
                desired = {
                    **current,
                    "history_days": 90 if alder else 180,
                    "velocity_hours": 12 if alder else 48,
                }
                if current != desired:
                    call("POST", "/settings", desired)
                print(
                    f"{bank}: connector verified; "
                    f"{desired['history_days']}-day history, "
                    f"{desired['velocity_hours']}-hour velocity"
                )
            finally:
                call("POST", "/auth/logout")
    admin.dispose()


if __name__ == "__main__":
    main()
