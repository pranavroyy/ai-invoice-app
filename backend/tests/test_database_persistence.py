from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

from alembic import command
from alembic.config import Config as AlembicConfig
import pymupdf
from sqlalchemy import create_engine, inspect, select
import uvicorn

from app.core.config import BACKEND_ROOT, Settings, get_settings
from app.db.models import InvoiceORM, LineItemORM, ReviewHistoryORM, VerificationResultORM
from app.db.session import get_session_factory
from app.main import create_app
from app.schemas.invoice import (
    FieldEvidence,
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceLineItem,
)
from app.services.extraction_storage import SqlExtractionStore


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _encode_multipart(
    field_name: str,
    filename: str,
    content_type: str,
    data: bytes,
) -> tuple[bytes, str]:
    boundary = f"----DbTest{uuid.uuid4().hex}"
    payload = b"".join(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode(
                "utf-8"
            ),
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
            data,
            f"\r\n--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    return payload, f"multipart/form-data; boundary={boundary}"


def _make_pdf_bytes(text: str = "InvoiceCheck AI DB Test") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _build_extraction(
    invoice_id: str,
    *,
    vendor_name: str | None = "Corner Cafe",
    invoice_number: str | None = "INV-2026-01",
    currency: str | None = "INR",
    invoice_date: date | None = date(2026, 9, 18),
    due_date: date | None = date(2026, 10, 18),
    subtotal: Decimal | None = Decimal("361.90"),
    tax_amount: Decimal | None = Decimal("18.10"),
    grand_total: Decimal | None = Decimal("380.00"),
    line_items: list[InvoiceLineItem] | None = None,
) -> InvoiceDataExtractionResponse:
    items = (
        line_items
        if line_items is not None
        else [
            InvoiceLineItem(
                description="Masala chai",
                quantity=Decimal("2"),
                unit_price=Decimal("40.00"),
                tax_rate=Decimal("5.0"),
                amount=Decimal("80.00"),
            ),
            InvoiceLineItem(
                description="Catering pack",
                quantity=Decimal("1"),
                unit_price=Decimal("281.90"),
                tax_rate=Decimal("5.0"),
                amount=Decimal("281.90"),
            ),
        ]
    )
    return InvoiceDataExtractionResponse(
        invoice_id=invoice_id,
        extraction_status="completed",
        model_name="gemini-2.5-flash",
        extracted_at=datetime.now(timezone.utc),
        data=InvoiceExtractedData(
            vendor_name=vendor_name,
            vendor_address="3 Example Street",
            vendor_tax_id="SPECIMEN-TAX-0003",
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            due_date=due_date,
            currency=currency,
            purchase_order_number=None,
            subtotal=subtotal,
            tax_amount=tax_amount,
            discount_amount=None,
            shipping_amount=None,
            grand_total=grand_total,
            line_items=items,
        ),
        evidence=[FieldEvidence(field_name="vendor_name", snippet=vendor_name or "")],
        warnings=[],
    )


class _RunningTestApp:
    def __init__(self, settings: Settings) -> None:
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: settings
        self.port = _find_free_port()
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.monotonic() + 5.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self.server.started:
            raise RuntimeError("Test Uvicorn server failed to start.")
        self.base_url = f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)
        self.app.dependency_overrides.clear()

    def request_json(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, object]:
        req_headers = {"Accept": "application/json", **(headers or {})}
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        elif method == "POST":
            body = b""

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            method=method,
            headers=req_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def request_raw(self, path: str) -> tuple[int, bytes, dict[str, str]]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read(), dict(resp.headers.items())
        except urllib.error.HTTPError as err:
            return err.code, err.read(), dict(err.headers.items())

    def upload_pdf(
        self,
        filename: str = "invoice.pdf",
        *,
        idempotency_key: str | None = None,
        text: str = "Sample PDF",
    ) -> tuple[int, dict[str, object]]:
        body, ctype = _encode_multipart(
            "file", filename, "application/pdf", _make_pdf_bytes(text)
        )
        headers = {"Content-Type": ctype}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        req = urllib.request.Request(
            f"{self.base_url}/api/invoices/upload",
            data=body,
            method="POST",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))


class DatabasePersistenceAndHistoryTests(unittest.TestCase):
    """Tests SQLAlchemy persistence, Alembic migrations, search/filter, retries, and duplicates."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.db_path = self.temp_path / "data" / "invoicecheck.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_url = f"sqlite:///{self.db_path.as_posix()}"
        self.settings = Settings(
            _env_file=None,
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            database_url=self.database_url,
        )
        self.store = SqlExtractionStore(self.settings.resolved_database_url)

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def test_alembic_upgrade_downgrade_upgrade(self) -> None:
        migration_db = self.temp_path / "alembic_test.db"
        migration_url = f"sqlite:///{migration_db.as_posix()}"

        cfg = AlembicConfig(str(BACKEND_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", migration_url)

        command.upgrade(cfg, "head")
        engine = create_engine(migration_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        self.assertTrue(
            {
                "invoices",
                "line_items",
                "verification_results",
                "review_history",
                "alembic_version",
            }.issubset(tables)
        )

        invoice_cols = {c["name"] for c in inspector.get_columns("invoices")}
        self.assertTrue(
            {
                "id",
                "original_filename",
                "stored_file_path",
                "upload_timestamp",
                "processing_status",
                "vendor_name",
                "invoice_number",
                "invoice_date",
                "due_date",
                "currency",
                "subtotal",
                "tax_amount",
                "grand_total",
                "verification_status",
            }.issubset(invoice_cols)
        )
        line_item_cols = {c["name"] for c in inspector.get_columns("line_items")}
        self.assertTrue(
            {"invoice_id", "description", "quantity", "unit_price", "tax_rate", "line_total"}.issubset(
                line_item_cols
            )
        )
        ver_cols = {c["name"] for c in inspector.get_columns("verification_results")}
        self.assertTrue(
            {"invoice_id", "check_name", "result", "explanation", "timestamp"}.issubset(
                ver_cols
            )
        )
        hist_cols = {c["name"] for c in inspector.get_columns("review_history")}
        self.assertTrue(
            {
                "invoice_id",
                "action",
                "changed_field",
                "previous_value",
                "new_value",
                "reason",
                "timestamp",
                "reviewer_identifier",
            }.issubset(hist_cols)
        )
        engine.dispose()

        command.downgrade(cfg, "base")
        engine = create_engine(migration_url)
        self.assertNotIn("invoices", set(inspect(engine).get_table_names()))
        engine.dispose()

        command.upgrade(cfg, "head")
        engine = create_engine(migration_url)
        self.assertIn("invoices", set(inspect(engine).get_table_names()))
        engine.dispose()

    def test_persistence_across_restart_search_filter_and_privacy(self) -> None:
        server1 = _RunningTestApp(self.settings)
        try:
            # 1. Retry safety via Idempotency-Key
            s1, first_up = server1.upload_pdf(
                "corner.pdf", idempotency_key="retry-key-1", text="Corner Cafe"
            )
            s2, retry_up = server1.upload_pdf(
                "corner.pdf", idempotency_key="retry-key-1", text="Corner Cafe"
            )
            self.assertEqual(s1, 201)
            self.assertEqual(s2, 201)
            self.assertEqual(first_up["id"], retry_up["id"])
            inv1_id = str(first_up["id"])

            # Verify stored_file_path/stored_filename is never leaked in API responses
            self.assertNotIn("stored_filename", first_up)
            self.assertNotIn("stored_file_path", first_up)

            # Verify /uploads is not mounted publicly
            pub_status, _, _ = server1.request_raw(f"/uploads/{inv1_id}.pdf")
            self.assertEqual(pub_status, 404)

            # Verify private file preview endpoint sets private no-store cache headers
            file_status, _, file_headers = server1.request_raw(
                f"/api/invoices/{inv1_id}/file"
            )
            self.assertEqual(file_status, 200)
            lower_headers = {k.lower(): v for k, v in file_headers.items()}
            self.assertIn("no-store", lower_headers.get("cache-control", ""))
            self.assertEqual(lower_headers.get("x-content-type-options"), "nosniff")

            # Upload two more distinct invoices
            _, up2 = server1.upload_pdf("metro.pdf", text="Metro Office")
            inv2_id = str(up2["id"])
            _, up3 = server1.upload_pdf("unverified.pdf", text="Unverified Draft")
            inv3_id = str(up3["id"])

            # Save extraction + verify inv1 and inv2 (inv2 missing invoice_number -> Needs Review)
            self.store.save_data_extraction(
                _build_extraction(inv1_id, vendor_name="Corner Cafe", invoice_number="CC-100")
            )
            server1.request_json(f"/api/invoices/{inv1_id}/verify", method="POST")

            # Edit inv1 field to verify review_history records changed_field, previous_value, new_value
            put_status, _ = server1.request_json(
                f"/api/invoices/{inv1_id}/data",
                method="PUT",
                payload={
                    "vendor_name": "Corner Cafe",
                    "vendor_address": "3 Example Street",
                    "vendor_tax_id": "SPECIMEN-TAX-0003",
                    "invoice_number": "CC-100",
                    "invoice_date": "2026-09-18",
                    "due_date": "2026-10-18",
                    "currency": "INR",
                    "purchase_order_number": "PO-99",
                    "subtotal": "361.90",
                    "tax_amount": "18.10",
                    "discount_amount": None,
                    "shipping_amount": None,
                    "grand_total": "380.00",
                    "line_items": [
                        {
                            "description": "Masala chai",
                            "quantity": "2",
                            "unit_price": "40.00",
                            "tax_rate": "5.0",
                            "amount": "80.00",
                        },
                        {
                            "description": "Catering pack",
                            "quantity": "1",
                            "unit_price": "281.90",
                            "tax_rate": "5.0",
                            "amount": "281.90",
                        },
                    ],
                },
            )
            self.assertEqual(put_status, 200)
            server1.request_json(f"/api/invoices/{inv1_id}/approve", method="POST", payload={})

            self.store.save_data_extraction(
                _build_extraction(
                    inv2_id,
                    vendor_name="Metro Office Supplies",
                    invoice_number=None,
                    grand_total=Decimal("120.00"),
                    subtotal=Decimal("100.00"),
                    tax_amount=Decimal("20.00"),
                    line_items=[InvoiceLineItem(description="Paper", amount=Decimal("100.00"))],
                )
            )
            server1.request_json(f"/api/invoices/{inv2_id}/verify", method="POST")
        finally:
            server1.stop()

        # Simulate backend restart with a brand-new FastAPI app instance reading the same DB
        server2 = _RunningTestApp(self.settings)
        try:
            list_status, all_invoices = server2.request_json("/api/invoices")
            self.assertEqual(list_status, 200)
            self.assertIsInstance(all_invoices, list)
            assert isinstance(all_invoices, list)
            self.assertEqual(len(all_invoices), 3)

            # Search by vendor
            _, by_vendor = server2.request_json(
                "/api/invoices?" + urllib.parse.urlencode({"vendor": "corner"})
            )
            assert isinstance(by_vendor, list)
            self.assertEqual([item["id"] for item in by_vendor], [inv1_id])
            self.assertEqual(by_vendor[0]["vendor_name"], "Corner Cafe")
            self.assertEqual(by_vendor[0]["invoice_number"], "CC-100")
            self.assertEqual(Decimal(str(by_vendor[0]["grand_total"])), Decimal("380.00"))

            # Search by invoice number
            _, by_num = server2.request_json(
                "/api/invoices?" + urllib.parse.urlencode({"invoice_number": "cc-100"})
            )
            assert isinstance(by_num, list)
            self.assertEqual([item["id"] for item in by_num], [inv1_id])

            # Filter by verification status
            _, verified_only = server2.request_json(
                "/api/invoices?" + urllib.parse.urlencode({"verification_status": "Verified"})
            )
            assert isinstance(verified_only, list)
            self.assertEqual([item["id"] for item in verified_only], [inv1_id])

            _, needs_review_only = server2.request_json(
                "/api/invoices?"
                + urllib.parse.urlencode({"verification_status": "Needs Review"})
            )
            assert isinstance(needs_review_only, list)
            self.assertEqual([item["id"] for item in needs_review_only], [inv2_id])

            _, unverified_only = server2.request_json(
                "/api/invoices?" + urllib.parse.urlencode({"verification_status": "Unverified"})
            )
            assert isinstance(unverified_only, list)
            self.assertEqual([item["id"] for item in unverified_only], [inv3_id])

            # Verify extraction-state + relational DB rows survived restart
            state_status, state_body = server2.request_json(
                f"/api/invoices/{inv1_id}/extraction-state"
            )
            self.assertEqual(state_status, 200)
            assert isinstance(state_body, dict)
            self.assertEqual(state_body["review"]["review_status"], "Approved")
            self.assertEqual(
                state_body["data_extraction"]["data"]["purchase_order_number"], "PO-99"
            )

            # Inspect relational tables directly
            session_factory = get_session_factory(self.settings.resolved_database_url)
            with session_factory() as session:
                inv_row = session.get(InvoiceORM, inv1_id)
                assert inv_row is not None
                self.assertEqual(inv_row.processing_status, "Approved")
                self.assertEqual(inv_row.verification_status, "Verified")

                li_rows = session.scalars(
                    select(LineItemORM).where(LineItemORM.invoice_id == inv1_id)
                ).all()
                self.assertEqual(len(li_rows), 2)

                vr_rows = session.scalars(
                    select(VerificationResultORM).where(
                        VerificationResultORM.invoice_id == inv1_id
                    )
                ).all()
                self.assertEqual(len(vr_rows), 5)

                rh_rows = session.scalars(
                    select(ReviewHistoryORM).where(ReviewHistoryORM.invoice_id == inv1_id)
                ).all()
                po_edits = [r for r in rh_rows if r.changed_field == "purchase_order_number"]
                self.assertEqual(len(po_edits), 1)
                self.assertIsNone(po_edits[0].previous_value)
                self.assertEqual(po_edits[0].new_value, "PO-99")
        finally:
            server2.stop()

    def test_duplicate_detection_against_db_similar_vendor_and_differing_amount(self) -> None:
        server = _RunningTestApp(self.settings)
        try:
            # Base invoice stored in DB
            _, up_base = server.upload_pdf("base.pdf", text="Base")
            base_id = str(up_base["id"])
            self.store.save_data_extraction(
                _build_extraction(
                    base_id,
                    vendor_name="Corner Cafe Pty Ltd",
                    invoice_number="2026-0918-0457",
                    grand_total=Decimal("380.00"),
                )
            )

            # New invoice with similar vendor name ("Corner Café") + matching invoice # + DIFFERENT amount (410.00)
            _, up_sim = server.upload_pdf("similar.pdf", text="Similar")
            sim_id = str(up_sim["id"])
            self.store.save_data_extraction(
                _build_extraction(
                    sim_id,
                    vendor_name="Corner Café",
                    invoice_number="2026-0918-0457",
                    subtotal=Decimal("390.48"),
                    tax_amount=Decimal("19.52"),
                    grand_total=Decimal("410.00"),
                    line_items=[InvoiceLineItem(description="Catering", amount=Decimal("390.48"))],
                )
            )
            ver_status, ver_body = server.request_json(
                f"/api/invoices/{sim_id}/verify", method="POST"
            )
            self.assertEqual(ver_status, 200)
            assert isinstance(ver_body, dict)
            self.assertEqual(ver_body["verification_status"], "Potential Duplicate")
            self.assertEqual(len(ver_body["duplicate_matches"]), 1)
            match = ver_body["duplicate_matches"][0]
            self.assertEqual(match["invoice_id"], base_id)
            self.assertFalse(match["amount_matches"])
            self.assertIn("similar vendor", match["match_reason"].lower())
            self.assertIn("differing grand total", match["match_reason"].lower())

            # Potential duplicates must NEVER be automatically rejected
            _, fetched_sim = server.request_json(f"/api/invoices/{sim_id}")
            assert isinstance(fetched_sim, dict)
            self.assertNotEqual(fetched_sim["status"], "Rejected")
            self.assertEqual(fetched_sim["status"], "Pending Review")
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
