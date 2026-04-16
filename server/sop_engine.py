"""
Deterministic SOP rules engine for order inquiry responses.

Maps (order_status, payment_mode, payment_status, product_type,
      product_status, cancel_reason) → exact prescribed response.

The LLM's job is to deliver the response naturally — NOT to decide what to say.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List


@dataclass
class SOPResponse:
    """The output of the SOP engine — everything the LLM needs to deliver."""
    response_text: str
    scenario_tag: str
    connect_to_cc: bool = False
    logistics_cc_conditions: Optional[str] = None
    no_input_rule: str = (
        "If no input is received 3 times consecutively, say: "
        '"Is there anything else I can do for you before we end this call. '
        "Please speak your product name or query to continue this call or "
        'I am afraid post this attempt the call will be disconnected." '
        "On the 4th no-input, disconnect the call."
    )


def _fmt_date(dt: Optional[datetime]) -> str:
    """Format a datetime for voice delivery."""
    if not dt:
        return "shortly"
    return dt.strftime("%B %d, %Y")


def _hours_remaining(complaint_created: Optional[datetime], now: datetime) -> str:
    """Calculate 48h minus ticket age, or 'at the earliest' if over."""
    if not complaint_created:
        return "48 hours"
    elapsed = now - complaint_created
    remaining = timedelta(hours=48) - elapsed
    if remaining.total_seconds() <= 0:
        return "at the earliest"
    hours = int(remaining.total_seconds() // 3600)
    return f"{hours} hours"


def resolve_sop(
    order_status: str,
    payment_mode: str,
    payment_status: str,
    product_type: str,
    product_status: str,
    cancel_reason: Optional[str],
    product_name: str = "your product",
    quantity: int = 1,
    dispatch_tat: Optional[datetime] = None,
    estimated_delivery: Optional[datetime] = None,
    refund_amount: Optional[float] = None,
    refund_mode: Optional[str] = None,
    complaint: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> SOPResponse:
    """
    Resolve the SOP-prescribed response for an order inquiry.

    Returns SOPResponse with the exact text to deliver and metadata.
    Covers the first 10 SOP scenarios.
    """
    now = now or datetime.now()

    # Normalize inputs
    os_upper = (order_status or "").upper().strip()
    ps_upper = (product_status or "").upper().strip()
    cr_upper = (cancel_reason or "").upper().strip()
    pm_upper = (payment_mode or "").upper().strip()
    pay_status_upper = (payment_status or "").upper().strip()

    dispatch_time = _fmt_date(dispatch_tat)
    tedd = _fmt_date(estimated_delivery)
    tedd_passed = estimated_delivery and estimated_delivery < now

    # ── SCENARIO 1 & 2: Confirmation Awaited (Prepaid / Prepaid+others) ──
    if pay_status_upper == "CONFIRMATION AWAITED":
        base = (
            "The order is yet to be confirmed as we have not yet received the "
            "payment for the order due to a payment gateway issue. "
            "In case the amount is already deducted from your payment source, "
            "we request you to wait for some time. If the payment is received, "
            "this order will be confirmed and details of dispatch will become available. "
            "In case we do not receive the payment, the amount will be auto-reversed "
            "to your payment source within 24 to 48 hours. "
            "If this does not happen, you can contact us for a status update. "
            "If payment is not deducted from your payment source, we request you to re-order."
        )
        if pm_upper not in ("PREPAID", "COD"):
            # Prepaid+others: additional note about blocked balances
            base += (
                " In case any Gift certificate code balance, GSO code balance, "
                "Club cash balance, or Cash Refund is blocked on the pending order, "
                "we request you to wait for cancellation by the system before reordering."
            )
        return SOPResponse(
            response_text=base,
            scenario_tag="Gateway Issue > Confirmation Awaited > Amount debited but order confirmation Pending",
            connect_to_cc=False,
        )

    # ── SCENARIO 3 & 6: Confirmed + CONFIRMED/WAITING TO BE DISPATCHED + Within TAT ──
    if (
        os_upper == "PROCESSING"
        and ps_upper in ("CONFIRMED", "WAITING TO BE DISPATCHED")
        and not cr_upper
    ):
        # Check if within dispatch TAT
        within_tat = dispatch_tat is None or dispatch_tat >= now

        if within_tat:
            text = (
                f"The product {product_name}, {quantity} quantity, is confirmed "
                f"and will be dispatched within {dispatch_time}. "
                f"The details of the shipment will be shared through SMS and email "
                f"after the product is shipped."
            )
            if not tedd_passed:
                text += f" The tentative estimated delivery date for the product is {tedd}."
            return SOPResponse(
                response_text=text,
                scenario_tag="Logistics > Inquiry (EDD Not crossed) > Before dispatch inquiry (Within Dispatch TAT)",
                connect_to_cc=False,
                logistics_cc_conditions=(
                    "Connect to CC only if: ticket pending >5 days, "
                    "worked-upon count >2, customer contacted >2 times in past 7 days"
                ),
            )

        # ── SCENARIO 4 & 7: Not dispatched within TAT — existing complaint ──
        if complaint:
            complaint_date = _fmt_date(complaint.get("created_at"))
            hours_left = _hours_remaining(complaint.get("created_at"), now)
            text = (
                f"We apologize for the delay in dispatch of the product. "
                f"As per our records, a complaint is already raised for this issue "
                f"on {complaint_date} and our team is working on the same. "
                f"An update will be shared regarding the product dispatch within "
                f"{hours_left} through SMS and email."
            )
            if not tedd_passed:
                text += f" The tentative estimated delivery date for the product is {tedd}."
            return SOPResponse(
                response_text=text,
                scenario_tag="Logistics > Not dispatched within TAT > Follow Up (existing complaint)",
                connect_to_cc=True,
                logistics_cc_conditions=(
                    "Connect to CC only if: ticket pending >5 days, "
                    "worked-upon count >2, customer contacted >2 times in past 7 days"
                ),
            )

        # ── SCENARIO 5 & 8: Not dispatched within TAT — new complaint ──
        text = (
            f"We apologize for the delay in dispatch of the product. "
            f"We will raise a complaint for this issue. "
            f"An update will be shared regarding the product dispatch within "
            f"48 hours through SMS and email."
        )
        if not tedd_passed:
            text += f" The tentative estimated delivery date for the product is {tedd}."
        return SOPResponse(
            response_text=text,
            scenario_tag="Logistics > Not dispatched within TAT > New complaint raised",
            connect_to_cc=True,
            logistics_cc_conditions=(
                "Connect to CC only if: ticket pending >5 days, "
                "worked-upon count >2, customer contacted >2 times in past 7 days"
            ),
        )

    # ── SCENARIO 9: Confirmed + COD + Cancelled + Customer Request OCR ──
    if (
        ps_upper == "CANCELLED"
        and pm_upper == "COD"
        and cr_upper == "CUSTOMER REQUEST -OCR"
    ):
        text = (
            f"As per the records, a cancellation request for the product "
            f"{product_name}, {quantity} quantity, has been successfully processed. "
            f"No refund is applicable as this was a cash on delivery order."
        )
        return SOPResponse(
            response_text=text,
            scenario_tag="Inquiry > OCR query > Existing online cancellation request (COD)",
            connect_to_cc=False,
        )

    # ── SCENARIO 10: Confirmed + COD + Cancelled + NOT FOUND ──
    if (
        ps_upper == "CANCELLED"
        and pm_upper == "COD"
        and cr_upper == "NOT FOUND"
    ):
        text = (
            f"We regret to inform that the product {product_name}, "
            f"{quantity} quantity, has been cancelled due to unavailability. "
            f"We tried to arrange the same, however, could not do so. "
            f"In order to avoid further delays, the product was cancelled from the order. "
            f"No refund is applicable as this was a cash on delivery order. "
            f"We sincerely apologize for the inconvenience."
        )
        return SOPResponse(
            response_text=text,
            scenario_tag="Cancellation > System Cancellation > QTY removed by FC (COD, Not Found)",
            connect_to_cc=True,
        )

    # ── SCENARIO 10b (bonus): Confirmed + COD + Cancelled + DELAY ──
    if (
        ps_upper == "CANCELLED"
        and pm_upper == "COD"
        and cr_upper == "DELAY"
    ):
        text = (
            f"We regret to inform that the product {product_name}, "
            f"{quantity} quantity, has been cancelled due to delay in dispatch "
            f"due to unavoidable circumstances. "
            f"No refund is applicable as this was a cash on delivery order."
        )
        return SOPResponse(
            response_text=text,
            scenario_tag="Cancellation > System Cancellation > QTY removed by FC (COD, Delay)",
            connect_to_cc=True,
        )

    # ── SCENARIO 11 (bonus): Confirmed + Prepaid + Cancelled + Customer OCR ──
    if (
        ps_upper == "CANCELLED"
        and pm_upper == "PREPAID"
        and cr_upper == "CUSTOMER REQUEST -OCR"
    ):
        refund_str = f"{refund_amount:.0f} rupees" if refund_amount else "the applicable amount"
        text = (
            f"{quantity} quantity of the product {product_name} has been cancelled "
            f"as per your request. A refund of {refund_str} has been initiated to "
            f"original payment source. It may take up to 5 to 7 working days for the "
            f"amount to reflect in your account or card statement. "
            f"You can check the status of refund from My Refunds Section in "
            f"Cash in My Account section."
        )
        return SOPResponse(
            response_text=text,
            scenario_tag="Inquiry > OCR query > Existing online cancellation request (Prepaid)",
            connect_to_cc=False,
        )

    # ── SCENARIO 12 (bonus): Confirmed + Prepaid + Cancelled + NOT FOUND ──
    if (
        ps_upper == "CANCELLED"
        and pm_upper == "PREPAID"
        and cr_upper == "NOT FOUND"
    ):
        refund_str = f"{refund_amount:.0f} rupees" if refund_amount else "the applicable amount"
        text = (
            f"We regret to inform that the product {product_name}, "
            f"{quantity} quantity, has been cancelled due to unavailability. "
            f"We tried to arrange the same, however, could not do so. "
            f"In order to avoid further delays, the product was cancelled from the order. "
            f"We sincerely apologize for the inconvenience. "
            f"A refund of {refund_str} has been credited in FirstCry cash refund. "
            f"You can check the status of refund from Cash refund section in "
            f"Cash in My Account Section."
        )
        return SOPResponse(
            response_text=text,
            scenario_tag="Cancellation > System Cancellation > QTY removed by FC (Prepaid, Not Found)",
            connect_to_cc=True,
        )

    # ── FALLBACK: Unknown scenario ──
    return SOPResponse(
        response_text=(
            f"I have the details of your order for {product_name}. "
            f"The current status is {product_status or order_status}. "
            f"For more specific assistance with this order, "
            f"I can connect you with our customer care team. "
            f"Would you like me to do that?"
        ),
        scenario_tag="Fallback > Unknown SOP scenario",
        connect_to_cc=True,
    )


def resolve_order_sop(
    order: Dict[str, Any],
    items: List[Dict[str, Any]],
    complaint: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Resolve SOP for an entire order — returns one SOPResponse per item.

    This is the main entry point called by the handler.
    """
    results = []
    now = datetime.now()

    order_status = order.get("status", "")
    payment_mode = order.get("payment_mode", "")
    payment_status = order.get("payment_status", "")
    dispatch_tat_raw = order.get("dispatch_tat")
    edd_raw = order.get("estimated_delivery")

    dispatch_tat = dispatch_tat_raw if isinstance(dispatch_tat_raw, datetime) else None
    edd = edd_raw if isinstance(edd_raw, datetime) else None

    for item in items:
        product_name = item.get("product_name") or item.get("name") or "your product"
        quantity = item.get("quantity", 1)

        sop = resolve_sop(
            order_status=order_status,
            payment_mode=payment_mode,
            payment_status=payment_status,
            product_type=item.get("product_type", "physical"),
            product_status=item.get("product_status", ""),
            cancel_reason=item.get("cancel_reason"),
            product_name=product_name,
            quantity=quantity,
            dispatch_tat=dispatch_tat,
            estimated_delivery=edd,
            refund_amount=item.get("refund_amount"),
            refund_mode=item.get("refund_mode"),
            complaint=complaint,
            now=now,
        )

        results.append({
            "product_name": product_name,
            "product_status": item.get("product_status", ""),
            "response": sop.response_text,
            "scenario": sop.scenario_tag,
            "connect_to_cc": sop.connect_to_cc,
        })

    return results
