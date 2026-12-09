"""Generate deterministic sample invoice PDFs and JPGs for Phase 7 verification."""

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
import pymupdf

SAMPLE_DIR = Path(__file__).resolve().parent


def _write_digital_pdf(filename: str, lines: list[str]) -> Path:
    path = SAMPLE_DIR / filename
    doc = pymupdf.open()
    page = doc.new_page()
    y = 64
    for line in lines:
        page.insert_text((54, y), line, fontsize=11)
        y += 18
    doc.save(path)
    doc.close()
    return path


def _render_text_image(
    lines: list[str],
    *,
    size: tuple[int, int] = (900, 520),
    font_size: int = 24,
    bg_color: str = "white",
    text_color: str = "black",
    margin_bg: str | None = None,
    rotate_deg: float = 0.0,
    blur_radius: float = 0.0,
) -> Image.Image:
    inner = Image.new("RGB", size, color=bg_color)
    draw = ImageDraw.Draw(inner)
    font = ImageFont.load_default(size=font_size)
    y = 32
    for line in lines:
        draw.text((32, y), line, fill=text_color, font=font)
        y += int(font_size * 1.45)

    if margin_bg:
        canvas = Image.new("RGB", (size[0] + 180, size[1] + 160), color=margin_bg)
        canvas.paste(inner, (90, 80))
        inner.close()
        result = canvas
    else:
        result = inner

    if rotate_deg:
        rotated = result.rotate(rotate_deg, expand=True, fillcolor=margin_bg or bg_color)
        result.close()
        result = rotated

    if blur_radius > 0:
        blurred = result.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        result.close()
        result = blurred

    return result


def generate_all() -> list[Path]:
    created: list[Path] = []

    # 1. Clean digital invoice
    created.append(
        _write_digital_pdf(
            "01_clean_digital_invoice.pdf",
            [
                "TAX INVOICE",
                "Vendor: Civic Supplies Pty Ltd",
                "Address: 100 Council Way, Melbourne",
                "Tax ID: ABN 12 345 678 901",
                "Invoice Number: CS-2026-001",
                "Invoice Date: 2026-10-15",
                "Due Date: 2026-11-15",
                "Currency: AUD",
                "PO Number: PO-401",
                "----------------------------------------",
                "Office Stationery Pack | Qty 4 | Unit 50.00 | Amount 200.00",
                "----------------------------------------",
                "Subtotal: 200.00",
                "Tax (10% GST): 20.00",
                "Grand Total: 220.00",
            ],
        )
    )

    # 2. Scanned invoice (image-only PDF, zero selectable text)
    scanned_img = _render_text_image(
        [
            "TAX INVOICE",
            "Vendor: Harbour Maintenance Co",
            "Invoice Number: HM-2026-044",
            "Invoice Date: 2026-11-02",
            "Due Date: 2026-12-02",
            "Currency: AUD",
            "Park Bench Repair   1 x 300.00   300.00",
            "Subtotal: 300.00",
            "Tax: 30.00",
            "Grand Total: 330.00",
        ],
        size=(960, 520),
        font_size=26,
    )
    buf = io.BytesIO()
    scanned_img.save(buf, format="PNG")
    scanned_img.close()
    scanned_pdf_path = SAMPLE_DIR / "02_scanned_invoice.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(36, 48, 560, 340), stream=buf.getvalue())
    doc.save(scanned_pdf_path)
    doc.close()
    created.append(scanned_pdf_path)

    # 3. JPG receipt invoice (white receipt on dark background, slight clockwise rotation)
    jpg_img = _render_text_image(
        [
            "Corner Cafe",
            "3 Example Street, Sampleton",
            "Tax ID: SPECIMEN-TAX-0003",
            "Receipt: 2026-0918-0457",
            "Date: 2026-09-18",
            "Currency: INR",
            "2 x Masala chai        80.00",
            "1 x Filter coffee      55.00",
            "2 x Veg sandwich      180.00",
            "1 x Banana bread       65.00",
            "TOTAL                 380.00",
            "incl. GST 5%           18.10",
            "Paid by card          380.00",
        ],
        size=(760, 620),
        font_size=24,
        margin_bg="#3b2618",
        rotate_deg=-2.0,
    )
    jpg_path = SAMPLE_DIR / "03_jpg_receipt_invoice.jpg"
    jpg_img.save(jpg_path, format="JPEG", quality=92)
    jpg_img.close()
    created.append(jpg_path)

    # 4. Blurry invoice (intentionally degraded low-contrast blurred photograph)
    blurry_img = _render_text_image(
        [
            "Greenfield Bakery",
            "Receipt: GB-881",
            "Date: 2026-10-03",
            "Sourdough Loaf 2 x 12.00 = 24.00",
            "Pastries       1 x 21.50 = 21.50",
            "TOTAL 45.50",
        ],
        size=(520, 280),
        font_size=14,
        bg_color="#dcdcdc",
        text_color="#6e6e6e",
        blur_radius=2.8,
    )
    blurry_path = SAMPLE_DIR / "04_blurry_invoice.jpg"
    blurry_img.save(blurry_path, format="JPEG", quality=50)
    blurry_img.close()
    created.append(blurry_path)

    # 5. Invoice with missing number
    created.append(
        _write_digital_pdf(
            "05_missing_number_invoice.pdf",
            [
                "INVOICE",
                "Vendor: Northside Catering",
                "Address: 22 Station Rd",
                "Date: 2026-11-10",
                "Currency: AUD",
                "Council Workshop Lunch | Qty 1 | Amount 150.00",
                "Subtotal: 150.00",
                "Tax: 15.00",
                "Grand Total: 165.00",
            ],
        )
    )

    # 6. Invoice with incorrect total
    created.append(
        _write_digital_pdf(
            "06_incorrect_total_invoice.pdf",
            [
                "TAX INVOICE",
                "Vendor: Metro Electrical Services",
                "Invoice Number: ME-2026-077",
                "Invoice Date: 2026-11-12",
                "Due Date: 2026-12-12",
                "Currency: AUD",
                "Streetlight Sensor | Qty 1 | Unit 100.00 | Amount 100.00",
                "Subtotal: 100.00",
                "Tax: 10.00",
                "Grand Total: 125.00",
            ],
        )
    )

    # 7. Duplicate invoice (similar vendor name + matching invoice number as #1)
    created.append(
        _write_digital_pdf(
            "07_duplicate_invoice.pdf",
            [
                "TAX INVOICE",
                "Vendor: Civic Supplies Ltd",
                "Address: 100 Council Way, Melbourne",
                "Tax ID: ABN 12 345 678 901",
                "Invoice Number: CS-2026-001",
                "Invoice Date: 2026-10-15",
                "Due Date: 2026-11-15",
                "Currency: AUD",
                "Office Stationery Pack | Qty 4 | Unit 50.00 | Amount 200.00",
                "Subtotal: 200.00",
                "Tax: 20.00",
                "Grand Total: 220.00",
            ],
        )
    )

    # 8. Invoice with multiple line items
    created.append(
        _write_digital_pdf(
            "08_multi_line_invoice.pdf",
            [
                "TAX INVOICE",
                "Vendor: Southern Roadworks Ltd",
                "Address: 88 Industrial Ave",
                "Tax ID: ABN 98 765 432 100",
                "Invoice Number: SR-2026-309",
                "Invoice Date: 2026-11-20",
                "Due Date: 2026-12-20",
                "Currency: AUD",
                "Traffic Cones | Qty 10 | Unit 15.25 | Amount 152.50",
                "Safety Vest   | Qty 5  | Unit 22.10 | Amount 110.50",
                "Line Paint    | Qty 3  | Unit 40.00 | Amount 120.00",
                "Labour Setup  | Qty 2  | Unit 58.50 | Amount 117.00",
                "Subtotal: 500.00",
                "Tax: 50.00",
                "Shipping: 25.00",
                "Discount: 15.00",
                "Grand Total: 560.00",
            ],
        )
    )

    return created


if __name__ == "__main__":
    for p in generate_all():
        print(f"Generated {p.name} ({p.stat().st_size} bytes)")
