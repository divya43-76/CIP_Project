"""
Income Certificate PDF Generator with High-Resolution QR Code
=============================================================
Generates Income Certificate PDFs with embedded QR codes that are scannable.
QR contains: https://tnedistrict.tn.gov.in/tneda/VerifyCerti.xhtml?certNo=<certNo>

Requirements: qrcode, reportlab, Pillow
"""

import os
import io
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from PIL import Image as PILImage
import qrcode


def generate_high_res_qr(url_data, dpi=300):
    """
    Generate high-resolution QR code. No resize or compression after generation.
    - ERROR_CORRECT_H, border=4 (quiet zone), box_size=10.
    - Returns PIL Image; save with 300 DPI for PDF embedding.
    """
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    if isinstance(url_data, str):
        qr.add_data(url_data.encode("utf-8"))
    else:
        qr.add_data(url_data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    return img


def create_income_certificate_pdf(
    output_path,
    certificate_number,
    holder_name,
    father_name,
    address,
    annual_income,
    issue_date=None,
    tahsildar_name="",
    district="Ranipet",
    taluk="Sholingur",
    qr_size_mm=45,
):
    """Generate Income Certificate PDF with embedded QR (no distortion)."""
    if issue_date is None:
        issue_date = datetime.now().strftime("%d/%m/%Y")

    verification_url = (
        f"https://tnedistrict.tn.gov.in/tneda/VerifyCerti.xhtml?certNo={certificate_number}"
    )
    qr_pil = generate_high_res_qr(verification_url)

    buf = io.BytesIO()
    qr_pil.save(buf, "PNG", dpi=(300, 300))
    buf.seek(0)

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )
    story = []
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "CustomTitle",
        parent=styles["Heading1"],
        fontSize=18,
        textColor=colors.HexColor("#1a237e"),
        spaceAfter=30,
        alignment=TA_CENTER,
        fontName="Helvetica-Bold",
    )
    body_style = ParagraphStyle(
        "CustomBody",
        parent=styles["Normal"],
        fontSize=11,
        textColor=colors.HexColor("#000000"),
        alignment=TA_LEFT,
        leading=14,
    )
    cert_no_style = ParagraphStyle(
        "CertNo",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#666666"),
        alignment=TA_RIGHT,
    )

    story.append(Paragraph("INCOME CERTIFICATE", title_style))
    story.append(Spacer(1, 10 * mm))
    story.append(Paragraph(f"Certificate No: {certificate_number}", cert_no_style))
    story.append(Spacer(1, 5 * mm))

    content = f"""
    <b>This is to certify that</b><br/><br/>
    <b>Name:</b> {holder_name}<br/>
    <b>S/o:</b> {father_name}<br/>
    <b>Address:</b> {address}<br/><br/>
    has an <b>Annual Income</b> of <b>Rs. {annual_income}/-</b> (Rupees {annual_income} only) per annum.<br/><br/>
    This certificate is issued based on the details furnished and verification conducted.<br/><br/>
    <b>Issue Date:</b> {issue_date}<br/>
    <b>District:</b> {district}<br/>
    <b>Taluk:</b> {taluk}<br/>
    """
    story.append(Paragraph(content, body_style))
    story.append(Spacer(1, 15 * mm))

    qr_img = RLImage(buf, width=qr_size_mm * mm, height=qr_size_mm * mm)
    story.append(qr_img)
    story.append(Spacer(1, 5 * mm))
    story.append(
        Paragraph(
            "Scan QR to verify: https://tnedistrict.tn.gov.in/tneda/VerifyCerti.xhtml",
            ParagraphStyle("Small", parent=styles["Normal"], fontSize=8, alignment=TA_CENTER),
        )
    )

    doc.build(story)
    return output_path


if __name__ == "__main__":
    out = create_income_certificate_pdf(
        output_path=os.path.join(os.path.dirname(__file__), "Income_Certificate_TN-4202512301111.pdf"),
        certificate_number="TN-4202512301111",
        holder_name="Sample Holder",
        father_name="Father Name",
        address="Street, Village, Taluk, District.",
        annual_income="1,50,000",
    )
    print("Generated:", out)
