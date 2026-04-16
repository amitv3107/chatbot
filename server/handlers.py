"""
E-commerce tool handler functions for the Gemini Live voice agent.
"""
import asyncio
import time
from datetime import datetime
from typing import Callable
from loguru import logger
from pipecat.services.llm_service import FunctionCallParams
from pipecat.frames.frames import EndTaskFrame, OutputTransportMessageFrame
from pipecat.processors.frame_processor import FrameDirection

import re
import db as ecom_db
from sop_engine import resolve_order_sop


def clean_email(email: str) -> str:
    """Clean up email address from voice transcription.
    Handles 'at' -> '@', 'dot' -> '.', removes spaces, and maps domains to example.com.
    """
    if not email:
        return ""
    # Lowercase and strip
    email = email.lower().strip()
    
    # Handle common number transcriptions
    num_map = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", 
               "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
    for word, digit in num_map.items():
        email = email.replace(word, digit)

    # Replace " at " with "@" (require spaces to avoid corrupting names like "natasha", "patel")
    email = re.sub(r'\s+at\s+', '@', email)
    # Replace " dot " with "." (require spaces to avoid corrupting names containing "dot")
    email = re.sub(r'\s+dot\s+', '.', email)
    # Remove all remaining spaces
    email = email.replace(" ", "")
    
    # For demo stability: if domain is not example.com, map it to example.com
    # This ensures we match the synthetic database users.
    if "@" in email:
        parts = email.split("@")
        if parts[1] not in ["example.com"]:
            email = f"{parts[0]}@example.com"
            
    return email


def _fmt_product(p: dict) -> dict:
    """Return a clean dict with key product fields for the LLM."""
    return {
        "id": p.get("id") or p.get("product_id"),
        "name": p.get("name") or p.get("product_name") or p.get("title"),
        "price": p.get("retail_price") or p.get("price") or p.get("cost"),
        "category": p.get("category"),
        "brand": p.get("brand"),
        "department": p.get("department"),
    }


def _fmt_order(o: dict) -> dict:
    """Return a clean dict with key order fields for the LLM."""
    result = {
        "order_id": o.get("order_id") or o.get("id"),
        "status": o.get("status"),
        "num_of_item": o.get("num_of_item"),
        "created_at": str(o.get("created_at") or "")[:19] or None,
        "shipped_at": str(o.get("shipped_at") or "")[:19] or None,
        "delivered_at": str(o.get("delivered_at") or "")[:19] or None,
        "returned_at": str(o.get("returned_at") or "")[:19] or None,
    }
    if o.get("customer_name"):
        result["customer_name"] = o["customer_name"]
    if o.get("customer_email"):
        result["customer_email"] = o["customer_email"]
    return result


async def get_current_time(params: FunctionCallParams):
    await params.result_callback(
        {"time": datetime.now().strftime("%A, %B %d, %Y %I:%M %p")}
    )


async def search_products_handler(params: FunctionCallParams):
    args = params.arguments
    results = await ecom_db.search_products(
        query=args.get("query", ""),
        category=args.get("category"),
        max_price=args.get("max_price"),
    )
    if not results:
        await params.result_callback({"result": "No products found matching your search."})
        return
    products = [_fmt_product(p) for p in results[:5]]
    await params.result_callback({"products_found": len(results), "products": products})


async def get_product_details_handler(params: FunctionCallParams):
    product = await ecom_db.get_product_details(str(params.arguments.get("product_id", "")))
    if not product:
        await params.result_callback({"result": "Product not found."})
        return
    await params.result_callback({"product": _fmt_product(product)})


async def check_stock_handler(params: FunctionCallParams):
    info = await ecom_db.check_stock(str(params.arguments.get("product_id", "")))
    if info.get("in_stock") is True:
        available = info.get("available", info.get("quantity", 0))
        total = info.get("quantity", 0)
        result = {"in_stock": True, "available_units": available, "total_units": total}
        if info.get("warehouses"):
            result["warehouses"] = info["warehouses"]
        await params.result_callback(result)
    elif info.get("in_stock") is False:
        await params.result_callback({"in_stock": False, "result": "Currently out of stock."})
    else:
        await params.result_callback({"result": info.get("message", "Stock info not available.")})


async def get_order_status_handler(params: FunctionCallParams):
    order_id = str(params.arguments.get("order_id", ""))
    logger.info(f"get_order_status called with order_id={order_id!r}")
    order = await ecom_db.get_order_status(order_id)
    logger.info(f"get_order_status result: {order}")
    if not order:
        await params.result_callback({"result": "No order found with that ID."})
        return
    await params.result_callback({"order": _fmt_order(order)})


async def get_customer_orders_handler(params: FunctionCallParams):
    identifier = clean_email(params.arguments.get("identifier", ""))
    orders = await ecom_db.get_customer_orders(
        identifier=identifier,
        limit=5,
    )
    if not orders:
        await params.result_callback({"result": "No orders found for this customer."})
        return
    formatted = [_fmt_order(o) for o in orders[:5]]
    await params.result_callback({"total_orders": len(orders), "orders": formatted})


async def get_categories_handler(params: FunctionCallParams):
    cats = await ecom_db.get_categories()
    if not cats:
        await params.result_callback({"result": "Categories not available."})
        return
    await params.result_callback({"categories": cats})


async def get_recommendations_handler(params: FunctionCallParams):
    args = params.arguments
    results = await ecom_db.get_recommendations(
        category=args.get("category"),
        budget=args.get("budget"),
        limit=3,
    )
    if not results:
        await params.result_callback({"result": "No recommendations available."})
        return
    await params.result_callback({"recommendations": [_fmt_product(p) for p in results]})


async def place_order_handler(params: FunctionCallParams):
    args = params.arguments
    email = clean_email(args.get("customer_email", ""))
    items_str = args.get("items", "")

    if not email:
        await params.result_callback({"error": "Customer email is required."})
        return

    # Lookup or create user
    user = await ecom_db.get_or_create_user(email)
    if not user:
        await params.result_callback({"error": f"Could not find or create customer with email: {email}"})
        return

    # Parse items string "pid:qty,pid:qty"
    items = []
    try:
        for pair in items_str.split(","):
            pair = pair.strip()
            if not pair:
                continue
            parts = pair.split(":")
            pid = parts[0].strip()
            qty = int(parts[1].strip()) if len(parts) > 1 else 1
            items.append({"product_id": pid, "quantity": qty})
    except (ValueError, IndexError):
        await params.result_callback({"error": f"Invalid items format. Use 'product_id:quantity' pairs separated by commas, e.g. '12345:2,67890:1'"})
        return

    if not items:
        await params.result_callback({"error": "No items specified."})
        return

    logger.info(f"place_order called for user {user['id']} ({email}), items: {items}")
    result = await ecom_db.place_order(user["id"], items)
    await params.result_callback(result)


async def get_order_sop_response_handler(params: FunctionCallParams):
    order_id = str(params.arguments.get("order_id", ""))
    logger.info(f"get_order_sop_response called with order_id={order_id!r}")

    # 1. Fetch full order details (with SOP columns)
    order = await ecom_db.get_order_full_details(order_id)
    if not order:
        await params.result_callback({"error": f"No order found with ID {order_id}."})
        return

    # 2. Fetch order items with product details
    items = await ecom_db.get_order_items_details(order_id)
    if not items:
        await params.result_callback({"error": f"No items found for order {order_id}."})
        return

    # 3. Check for existing complaints (for NDWT scenarios)
    complaint = await ecom_db.get_complaint_for_order(order_id)

    # 4. Run SOP engine
    sop_results = resolve_order_sop(order, items, complaint)

    # 5. Build response
    connect_to_cc = any(r["connect_to_cc"] for r in sop_results)

    # Combine responses for multi-item orders
    if len(sop_results) == 1:
        response_text = sop_results[0]["response"]
        scenario = sop_results[0]["scenario"]
    else:
        parts = []
        for i, r in enumerate(sop_results, 1):
            parts.append(f"For item {i}, {r['product_name']}: {r['response']}")
        response_text = " ".join(parts)
        scenario = ", ".join(r["scenario"] for r in sop_results)

    result = {
        "sop_response": response_text,
        "scenario": scenario,
        "connect_to_cc": connect_to_cc,
        "instruction": (
            "Deliver the sop_response text EXACTLY to the customer in their language. "
            "Do NOT add, remove, or change any information. "
            "Translate naturally but preserve all details (dates, amounts, instructions)."
        ),
    }

    if connect_to_cc:
        result["cc_note"] = (
            "If the customer asks to speak to an agent or connect to customer care, "
            "acknowledge their request, let them know you are transferring them, "
            "and then end the call gracefully."
        )

    logger.info(f"SOP response for order {order_id}: scenario={scenario}, cc={connect_to_cc}")
    await params.result_callback(result)


async def process_return_handler(params: FunctionCallParams):
    args = params.arguments
    email = clean_email(args.get("customer_email", ""))
    order_id = args.get("order_id", "")
    reason = args.get("reason", "")

    if not email:
        await params.result_callback({"error": "Customer email is required."})
        return
    if not order_id:
        await params.result_callback({"error": "Order ID is required."})
        return

    # Lookup user
    user = await ecom_db.get_user_by_email(email)
    if not user:
        await params.result_callback({"error": f"No customer found with email: {email}"})
        return

    logger.info(f"process_return called for order {order_id}, user {user['id']} ({email}), reason: {reason}")
    result = await ecom_db.process_return(int(order_id), user["id"])
    await params.result_callback(result)


def make_transfer_handler() -> Callable:
    """Factory that returns a request_transfer handler tracking non-eligible attempts."""
    _deflect_count = 0

    async def request_transfer_handler(params: FunctionCallParams):
        nonlocal _deflect_count
        eligible = params.arguments.get("eligible", False)

        if eligible:
            logger.info("Transfer requested — eligible (connect_to_cc=true)")
            await params.result_callback({
                "action": "transfer",
                "instruction": "Say 'I understand, let me connect you with our customer care team.' Then call end_session.",
            })
            return

        _deflect_count += 1
        logger.info(f"Transfer requested — not eligible, attempt {_deflect_count}/3")

        if _deflect_count > 3:
            logger.info("Transfer forced after 3 deflections")
            await params.result_callback({
                "action": "transfer",
                "instruction": "Customer has insisted multiple times. Say 'I understand, let me connect you with our customer care team.' Then call end_session.",
            })
            return

        await params.result_callback({
            "action": "deflect",
            "instruction": "Tell the customer exactly: 'I can handle your calls.' Then continue helping them.",
            "attempt": _deflect_count,
        })

    return request_transfer_handler


def make_end_session_handler(llm_service=None) -> Callable:
    """Factory that returns an end_session handler which terminates the pipeline."""
    _session_start = time.monotonic()
    END_SESSION_GUARD_SECS = 8  # ignore end_session during greeting

    async def end_session_handler(params: FunctionCallParams):
        elapsed = time.monotonic() - _session_start
        if elapsed < END_SESSION_GUARD_SECS:
            logger.warning(f"end_session blocked — only {elapsed:.1f}s since session start (guard={END_SESSION_GUARD_SECS}s)")
            await params.result_callback({"success": False, "reason": "Session just started. Please ask the customer if they need anything first."})
            return
        logger.info("end_session called — terminating pipeline")
        await params.result_callback({"success": True, "message": "Session ending. Say goodbye now."})
        if llm_service:
            await asyncio.sleep(2.5)
            await llm_service.push_frame(OutputTransportMessageFrame(message={
                "label": "rtvi-ai",
                "type": "server-message",
                "data": {"type": "session-end"},
            }))
            await asyncio.sleep(0.2)
            await llm_service.push_frame(EndTaskFrame(), FrameDirection.UPSTREAM)
            await llm_service.push_frame(EndTaskFrame(), FrameDirection.DOWNSTREAM)

    return end_session_handler
