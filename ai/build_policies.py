"""Optional rebuild with reportlab and pypdf. Produce the PDF pages and search passages together."""

from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from pypdf import PdfReader
import json

root = Path(__file__).resolve().parents[1] / "frontend" / "public" / "policies"
window = 7
policies = {
    "Returns": [
        (
            "Starting a return",
            "Count from the delivery of each item",
            [
                (
                    "Return window",
                    f"The return window is {window} calendar days from delivery. Delivery is day 0. You can start a return on days 0 through {window}, including weekends and holidays. Day {window} is the last eligible day. The window closes on day {window + 1}. An item in transit must arrive before you can request a return.",
                ),
                (
                    "Making a request",
                    "Send Return followed by the order ID. Attach a clear photo of the full product for comparison with the catalog. If it matches, check the item and estimated refund. Choose Yes to register the request or No to cancel. Confirm within the return window. Pickup can happen later.",
                ),
                (
                    "Condition and contents",
                    "For a change of mind, send back the complete set with accessories, manuals, gifts and original tags. Try footwear indoors. Outdoor wear or missing parts can prevent a change-of-mind refund. Keep the original packaging for pickup.",
                ),
                (
                    "Wrong or damaged items",
                    "Describe what arrived and attach a clear photo of the item and packaging. Keep the packaging until pickup. A photo comparison helps document the problem. It cannot prove authenticity. For faults that appear later, consult the warranty for your product.",
                ),
            ],
        ),
        (
            "Pickup and refunds",
            "Pickup, warehouse check-in and repayment are separate steps",
            [
                (
                    "Return pickup",
                    "Standard return pickup is free. Expect collection within 2 to 3 business days after you register the request. If the courier misses the slot, ask support to reschedule using the order ID. Keep the pickup receipt.",
                ),
                (
                    "Packing electronics",
                    "Pack headphones, cameras and phones with the supplied cables and cases. Back up your files and remove SIM and memory cards. When safe, sign out, remove screen locks and reset the device before packing it.",
                ),
                (
                    "Refund timing",
                    "Warehouse check-in takes up to 2 business days after the item reaches the warehouse. Allow 5 to 7 business days after check-in for the refund to reach the original payment method. Business days exclude weekends and public holidays.",
                ),
                (
                    "Refund amount",
                    "The refund covers the amount paid for the item after discounts. An optional express shipping fee is refundable only if the store delivered the wrong item or a damaged item. For an overdue refund, contact support with the order ID and pickup receipt.",
                ),
            ],
        ),
    ],
    "Shipping": [
        (
            "Rates and delivery",
            "Delivery estimates begin at dispatch",
            [
                (
                    "Standard shipping",
                    "Standard shipping costs INR 79 per order when the subtotal after discounts is below INR 1,000. At INR 1,000 or more, standard shipping is free. Standard delivery normally takes 3 to 5 business days after dispatch.",
                ),
                (
                    "Express shipping",
                    "Express shipping costs INR 149 per order at any subtotal. Express delivery normally takes 1 to 2 business days after dispatch. Check availability for the delivery postal code at checkout.",
                ),
                (
                    "Dispatch times",
                    "Orders placed before 2 pm IST on a business day normally leave the warehouse that day. Orders placed at or after the cutoff or on a non-business day normally leave on the next business day. Processing and transit estimates exclude weekends and public holidays.",
                ),
                (
                    "Split shipments",
                    "Items from different warehouses may arrive separately. Each parcel has its own tracking record. The shipping fee applies once per order. For a return, use the actual delivery of the individual item, even if other parcels arrive later.",
                ),
            ],
        ),
        (
            "Tracking and issues",
            "Use the tracking record for the parcel in question",
            [
                (
                    "Tracking a parcel",
                    "Send Track followed by the order ID. The first tracking scan can take up to 24 hours after dispatch. If the estimated arrival has passed, contact support with your order ID and the last tracking event.",
                ),
                (
                    "Address changes and missed attempts",
                    "Request an address correction before dispatch. Once a parcel has shipped, the delivery address is fixed. If you miss delivery, the courier makes one more attempt on the next business day.",
                ),
                (
                    "Marked delivered but missing",
                    "Check with reception, other household members and any safe delivery location. If the parcel is missing, contact support within 48 hours of the delivery scan. Include your order ID and the time shown in tracking.",
                ),
                (
                    "Damage during shipping",
                    "Photograph the shipping box and the damaged item before discarding packaging. Report visible damage within 48 hours of delivery for a carrier claim. The carrier reporting deadline applies only to the carrier claim. Store returns follow the separate Returns policy.",
                ),
            ],
        ),
    ],
    "Warranty": [
        (
            "Coverage by product",
            "Warranty coverage starts on delivery of the item",
            [
                (
                    "Phones and cameras",
                    "Smartphones and cameras carry a 12-month warranty from delivery for manufacturing defects. A faulty camera sensor or charging port under normal use may qualify. Screen damage from an impact is excluded.",
                ),
                (
                    "Headphones and headsets",
                    "Headphones and gaming headsets carry a 12-month warranty from delivery for manufacturing defects. A failed speaker, defective microphone or charging fault under normal use may qualify. Normal cushion wear and gradual battery ageing are excluded.",
                ),
                (
                    "Shoes and sneakers",
                    "Footwear carries a 90-calendar-day warranty from delivery for manufacturing defects. Seam failure or sole separation under normal use may qualify. A preference for another size and ordinary tread wear fall outside this coverage.",
                ),
                (
                    "Exclusions and other claims",
                    "The warranty excludes accidental damage, liquid exposure, loss, theft, cosmetic scratches and unauthorised repairs. For an item that arrived damaged, see the Returns and Shipping policies. Warranty service does not extend the store return window.",
                ),
            ],
        ),
        (
            "Repairs and replacements",
            "The service centre assesses the fault before arranging a repair",
            [
                (
                    "Submitting a warranty claim",
                    "Provide the order ID, purchase invoice, fault description and a clear photo. Share a serial number privately with the service centre only if requested. Keep passwords and payment details out of photos.",
                ),
                (
                    "Sending an item for service",
                    "The service centre sends intake instructions within 2 business days of the claim. Before shipping, back up your data and remove accounts, SIM cards and personal storage. Pack the item securely and keep the courier receipt.",
                ),
                (
                    "Diagnosis and repair",
                    "Diagnosis normally takes 3 to 5 business days after the service centre receives the item. Covered repairs are free and normally take 7 to 10 business days after diagnosis. Parts availability may extend repair time. Service estimates exclude weekends and public holidays.",
                ),
                (
                    "Replacement or paid service",
                    "If the service centre cannot repair a covered fault, an equivalent replacement carries the remaining original warranty. The coverage end date stays the same. For an excluded fault, the service centre provides a quote before any paid work begins.",
                ),
            ],
        ),
    ],
}

out = []
for name, pages in policies.items():
    path = root / (name + ".pdf")
    c = canvas.Canvas(str(path), pagesize=(595, 842), invariant=1)
    c.setTitle(name + " policy | Resolve")
    c.setAuthor("Resolve")

    def label(x, y, s, font="Helvetica", size=12, col="#292721"):
        assert x + stringWidth(s, font, size) <= 552, s
        c.setFillColor(col)
        c.setFont(font, size)
        c.drawString(x, y, s)

    for n, (title, intro, items) in enumerate(pages, 1):
        label(46, 782, "Resolve", "Times-Bold", 25)
        label(360, 786, name.upper() + "    /    STORE POLICY", "Helvetica-Bold", 10)
        c.setStrokeColor("#e85828")
        c.line(46, 760, 549, 760)
        label(46, 700, title, "Times-Roman", 39)
        label(46, 664, intro, "Helvetica-Bold", 14, "#bb3f19")
        for j, (h, body) in enumerate(items):
            y = 603 - 132 * j
            label(
                46, y, "%02d" % ((n - 1) * 4 + j + 1), "Helvetica-Bold", 12, "#bc411f"
            )
            label(85, y, h, "Helvetica-Bold", 15)
            lines = simpleSplit(body, "Helvetica", 12, 460)
            assert len(lines) <= 5
            for k, line in enumerate(lines):
                label(85, y - 25 - 17 * k, line)
            out.append({"file": name + ".pdf", "page": n, "text": h + ". " + body})
        c.setStrokeColor("#dcd9d1")
        c.line(46, 76, 549, 76)
        label(46, 50, "RESOLVE     /     SAMPLE STORE HANDBOOK", "Helvetica-Bold", 9)
        label(510, 50, f"{n}   /   2", "Helvetica", 10)
        c.showPage()
    c.save()
    pdf = PdfReader(path)
    assert len(pdf.pages) == 2
    for page, (_, _, items) in zip(pdf.pages, pages):
        text = " ".join(page.extract_text().split())
        assert all(body in text for _, body in items)
next(
    d
    for d in out
    if d["file"] == "Returns.pdf" and d["text"].startswith("Return window.")
)["windowDays"] = window
(root / "index.json").write_text(json.dumps(out, indent=2))
