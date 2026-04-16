# FirstCry Voice Assistant — Demo & Test Q&A

> Based on actual data in PostgreSQL: 200K users, 100K products, 1M orders, 1.75M order items, 130K inventory rows, 5K complaints.
> Email format: `{firstname}{lastname}{userid}@example.com` (e.g. `aaravsharma1@example.com`)
> User IDs: 1–200,000 | Order IDs: 1–1,000,000 | Product IDs: 1–100,000
> Order statuses: Complete (35%), Shipped (30%), Processing (20%), Cancelled (10%), Returned (5%)
> Payment modes: COD (35%), Prepaid (40%), Mixed (20%), Cheque (5%)
> SOP columns: payment_mode, payment_status, product_status, cancel_reason, refund_amount on orders/items

### Customer Profile Selection (Pre-Call Setup)

Before starting a call, the operator selects a customer profile from the login screen. When a profile is selected:
- **Bot greets by name**: "Hello [name]! How can I help you today?"
- **No email/phone prompts**: The bot already has the customer's email and uses it directly for `place_order`, `get_customer_orders`, and `process_return`.
- **Faster flows**: Order placement skips the email collection step entirely.

If no profile is selected, the bot falls back to asking for email when needed (original behavior).

---

## Product Discovery (Questions 1–5)

### Q1: "Show me baby care products"
**Expected:** Bot calls `search_products(query="baby care")` → returns up to 5 products from the "Baby Care" category with names like "Johnson's Baby Lotion", "Himalaya Baby Cream", etc. Bot summarizes: "I found some baby care products — the top one is..."
**Tests:** Product search by category keyword.

### Q2: "I'm looking for jeans under 2000 rupees"
**Expected:** Bot calls `search_products(query="jeans", max_price=2000)` → returns products from brands like Levi's, Wrangler, Lee, Pepe Jeans in the ₹799–₹1,999 range. Bot summarizes top options with prices.
**Tests:** Product search with price filter.

### Q3: "What categories do you have?"
**Expected:** Bot calls `get_categories()` → returns all 28 categories: Tops & Tees, Jeans, Dresses, Baby Care, Baby Food & Feeding, Baby Clothing, Kids Clothing, Baby Gear, Toys & Games, Kids Footwear, Nursery & Decor, Ethnic Wear, Footwear, Accessories, etc.
**Tests:** Category listing.

### Q4: "Recommend something for a baby under 1000 rupees"
**Expected:** Bot calls `get_recommendations(category="baby", budget=1000)` → returns baby products (Baby Care, Baby Clothing, Baby Food & Feeding) priced under ₹1,000. Bot describes top picks conversationally.
**Tests:** Recommendations with category + budget filter.

### Q5: "Tell me more about product 5678"
**Expected:** Bot calls `get_product_details(product_id="5678")` → returns full details: name, brand, category, retail_price, department. Bot reads out: "That's a [Brand] [Product Name], priced at rupees [price], in the [category] category."
**Tests:** Product detail lookup by ID.

---

## Stock & Availability (Questions 6–7)

### Q6: "Is product 100 in stock?"
**Expected:** Bot calls `check_stock(product_id="100")`. Bot should ONLY say "Yes, it's in stock" or "Sorry, it's currently out of stock." Must NOT reveal exact quantities, warehouse names, or warehouse counts.
**Tests:** Stock check — verify no quantity/warehouse details leaked.

### Q7: "Do you have Nike shoes available?"
**Expected:** Bot calls `search_products(query="Nike shoes")` → finds Nike products in Footwear/Active categories → then bot may call `check_stock` on the top result. Bot says "Yes, the [product name] is available" or "Sorry, it's out of stock right now." No exact stock numbers.
**Tests:** Product search → stock check flow, no quantity disclosure.

---

## Order Status & Tracking (Questions 8–12)

### Q8: "Track my order, my email is aaravsharma1@example.com"
**Expected:** Bot calls `get_customer_orders(identifier="aaravsharma1@example.com")` → returns up to 5 recent orders with order_id, status, dates. Bot summarizes: "I found [N] orders. Your most recent order [ID] is currently [status]..." Bot must NOT call check_stock or mention stock availability.
**Tests:** Order lookup by email — no stock details.

### Q9: "What's the status of order 500000?"
**Expected:** Bot calls `get_order_status(order_id="500000")` → returns order details (status, dates, item count). Bot says: "Order five lakh is currently [status], placed on [date]." Must NOT call check_stock or mention item availability.
**Tests:** Direct order ID lookup — no stock details.

### Q10: "What items are in order 500000?"
**Expected:** Bot calls `get_order_status(order_id="500000")` → returns order info. Bot reports the order details (status, number of items, dates). Must NOT call check_stock. If the customer wants to know product names, the bot can note the product IDs from order_items but should NOT check their current stock.
**Tests:** Order items query — verify no stock check is triggered.

### Q11: "Check order 750000"
**Expected:** Bot calls `get_order_status(order_id="750000")` → returns status. If Shipped: "Your order seven lakh fifty thousand was shipped on [date] and is on its way." If Complete: "It was delivered on [date]."
**Tests:** Order status with natural number pronunciation.

### Q12: "I want to know about my orders. Email is rohanjoshi150@example.com"
**Expected:** Bot calls `get_customer_orders(identifier="rohanjoshi150@example.com")` → lists recent orders. Bot reads out order IDs, statuses, and dates conversationally.
**Tests:** Multi-order listing for a customer.

---

## New Order Placement (Questions 13–16)

### Q13: "I want to order a Nike t-shirt"
**Expected flow (with customer profile selected):**
1. Bot calls `search_products(query="Nike t-shirt")` → finds Nike products in Tops & Tees
2. Bot presents options: "I found a few Nike t-shirts. The [name] is priced at rupees [price]. Would you like to order it?"
3. User confirms → Bot asks: "How many would you like?"
4. User says "2" → Bot calls `check_stock(product_id="XXXX")` to verify availability (says "in stock" not quantity)
5. Bot confirms: "So that's 2 units of [product] at rupees [price] each. Shall I place the order?"
6. Bot calls `place_order(customer_email="[profile email]", items="XXXX:2")` — uses the known email from the customer profile, does NOT ask for email or phone
7. Bot responds: "Your order has been placed! Order ID is [number], status is processing."
**Tests:** Full order placement flow with customer profile — no email prompt.
**Note:** New orders get SOP defaults: payment_mode=PREPAID, payment_status=Confirmed, product_status=CONFIRMED, dispatch_tat=NOW()+3 days.

### Q14: "Order product 1234, quantity 3"
**Expected (with profile):** Bot calls `check_stock(product_id="1234")` → if available, confirms details → calls `place_order(customer_email="[profile email]", items="1234:3")` using the known profile email. Returns order_id and status.
**Expected (without profile):** Bot asks for email first, then proceeds.
**Tests:** Order with profile vs without profile.

### Q15: "I'd like to buy 2 different items — product 100 and product 200"
**Expected flow:**
1. Bot confirms: "You'd like product 100 and product 200. How many of each?"
2. User: "1 of each"
3. Bot checks stock for both (says "in stock" or "out of stock", no quantities)
4. Bot calls `place_order(customer_email="[profile email]", items="100:1,200:1")` — uses profile email
5. Returns order confirmation with total items count.
**Tests:** Multi-item order placement with profile.

### Q16: "Place an order for baby diapers for me"
**Expected flow:**
1. Bot calls `search_products(query="baby diapers")` → finds products in Baby Care
2. Bot presents options with prices
3. User picks one → Bot asks quantity only (not email — profile already known)
4. Bot checks stock (in stock / out of stock only) → confirms → calls `place_order`
**Tests:** Order flow starting from a product search — email never asked.

---

## Return Processing (Questions 17–20)

### Q17: "I want to return an order."
**Expected flow (with customer profile selected):**
1. Bot calls `get_customer_orders(identifier="[profile email]")` → lists recent orders using known email
2. Bot identifies which orders have status "Complete" (those are returnable)
3. Bot asks: "I see you have order [ID] delivered on [date]. Would you like to return this one?"
4. User confirms → Bot asks: "What's the reason for the return?"
5. User gives reason → Bot calls `process_return(customer_email="[profile email]", order_id="XXXX", reason="...")`
6. Bot responds: "Your return has been processed for order [ID]. The status is now Returned."
**Tests:** Full return flow with profile — no email prompt, case-insensitive status check (accepts "Complete", "complete", "delivered").

### Q18: "Return order 250000, email amitsingh88@example.com, wrong size"
**Expected:** Bot calls `process_return(customer_email="amitsingh88@example.com", order_id="250000", reason="wrong size")`. If order is Complete → return processed. If order is Shipped/Processing → error: "Only delivered orders can be returned." If order belongs to different user → error.
**Tests:** Direct return with all details provided upfront.

### Q19: "I received a damaged product. Order 100000. My email is shreyadeshmukh9999@example.com"
**Expected:** Bot identifies this as a return request → calls `process_return(customer_email="shreyadeshmukh9999@example.com", order_id="100000", reason="damaged product")`. Appropriate response based on order status.
**Tests:** Return with reason provided naturally in conversation.

### Q20: "Can I return order 900000? Email: sakshimehta180000@example.com"
**Expected:** Bot calls `process_return(...)`. If order status is "Processing" or "Shipped" → "Sorry, order nine lakh cannot be returned yet. It's currently [status]. Only delivered orders can be returned." If "Complete" → processes the return. If "Cancelled" → "This order was cancelled and cannot be returned."
**Tests:** Return rejection for non-delivered orders.

---

## SOP-Driven Order Inquiry (Questions 21–40)

> Order inquiry responses are generated by a **deterministic SOP engine** — the LLM delivers the exact prescribed response, translated naturally into the customer's language.

### SOP 1: Confirmation Awaited — Prepaid Gateway Issue

#### Q21: "Hi, I placed order number 28902 but haven't received any confirmation. Can you check?"
**Expected:** Bot calls `get_order_status(order_id="28902")` → then `get_order_sop_response(order_id="28902")`.
**SOP response must include:** "order is yet to be confirmed", "payment gateway issue", "amount will be auto-reversed to your payment source within 24 to 48 hours", "if payment is not deducted, we request you to re-order."
**Connect to CC:** No.
**Tests:** Confirmation Awaited (Prepaid) — gateway issue, exact SOP wording.
**DB data:** Order 28902 | Pooja Tiwari | poojatiwari47062@example.com | Mothercare High Chair - Teal

#### Q22: "Mera order 29502 ka status kya hai? Payment deduct ho gaya lekin confirmation nahi aaya."
**Expected:** Same SOP as Q21 but delivered in Hindi/Hinglish. Key phrases translated naturally: "payment gateway issue" → "payment gateway ki wajah se", "24 to 48 hours" → "24 se 48 ghante".
**Tests:** Confirmation Awaited in Hindi — same SOP content, Hindi delivery.
**DB data:** Order 29502 | Prateek Banerjee | prateekbanerjee198174@example.com | Tommy Hilfiger Crossbody Bag - Olive

### SOP 2: Not Dispatched Within TAT — Existing Complaint (NDWT Follow-Up)

#### Q23: "I want to know about order 50006. When will it be shipped?"
**Expected:** Bot calls `get_order_sop_response(order_id="50006")`.
**SOP response must include:** "apologize for the delay in dispatch", "complaint is already raised for this issue on August 23, 2023", "team is working on the same", "update will be shared... at the earliest through SMS and email".
**Connect to CC:** Yes — if customer asks to speak to an agent, acknowledge and end call.
**Tests:** NDWT with existing complaint — complaint date, hours remaining, CC flag.
**DB data:** Order 50006 | Riya Gupta | riyagupta189206@example.com | Fisher-Price High Chair - Blue + Horlicks Junior Teether - Purple

#### Q24: "Order number 50006 ke baare mein update chahiye, mera High Chair abhi tak nahi aaya."
**Expected:** Same SOP as Q23 in Hindi. Multi-item order — should get response for each item.
**Tests:** NDWT existing complaint, Hindi, multi-item order.

### SOP 3: Not Dispatched Within TAT — New Complaint

#### Q25: "My order 49805 hasn't been shipped yet. It's been way too long!"
**Expected:** Bot calls `get_order_sop_response(order_id="49805")`.
**SOP response must include:** "apologize for the delay in dispatch", "will raise a complaint for this issue", "update will be shared regarding the product dispatch within 48 hours through SMS and email".
**Connect to CC:** Yes.
**Tests:** NDWT without existing complaint — new complaint creation, 48-hour SLA.
**DB data:** Order 49805 | Prateek Chopra | prateekchopra155531@example.com | Hanes Cotton Socks Pack - Orange

#### Q26: "Order 49809 kab dispatch hoga? Bahut time ho gaya hai."
**Expected:** Same SOP as Q25 in Hindi. Product: Fisher-Price Night Lamp - Brown.
**Tests:** NDWT new complaint, Hindi delivery.
**DB data:** Order 49809 | Prateek Jain | prateekjain115011@example.com

### SOP 4: Cancelled COD — Customer Request (OCR)

#### Q27: "I cancelled my order 49919. Can you confirm the cancellation is done?"
**Expected:** Bot calls `get_order_sop_response(order_id="49919")`.
**SOP response must include:** "cancellation request for the product Global Desi Salwar Suit - Purple... has been successfully processed", "No refund is applicable as this was a cash on delivery order."
**Connect to CC:** No.
**Tests:** COD cancellation by customer — no refund, confirmation only.
**DB data:** Order 49919 | Kriti Nair | kritinair87895@example.com

#### Q28: "Order 49933 ka cancellation ho gaya kya? Maine khud cancel kiya tha."
**Expected:** Same SOP as Q27 in Hindi. Product: Maxi-Cosi Baby Carrier - Yellow.
**Tests:** COD OCR cancellation, Hindi.
**DB data:** Order 49933 | Deepika Joshi | deepikajoshi155458@example.com

### SOP 5: Cancelled COD — Not Found (Unavailability)

#### Q29: "Why was my order 49944 cancelled? I didn't ask for cancellation!"
**Expected:** Bot calls `get_order_sop_response(order_id="49944")`.
**SOP response must include:** "regret to inform", "cancelled due to unavailability", "tried to arrange the same, however, could not do so", "No refund is applicable as this was a cash on delivery order", "sincerely apologize for the inconvenience".
**Connect to CC:** Yes.
**Tests:** System cancellation (Not Found) on COD — apology, unavailability, no refund, CC offered.
**DB data:** Order 49944 | Tara Rawat | tararawat99254@example.com | Crocs Kids Sneakers - Blue + Chicco Baby Diapers Pack - Black

#### Q30: "Mera order 49944 kyun cancel ho gaya? Mujhe Crocs Kids Sneakers chahiye the."
**Expected:** Same SOP as Q29 in Hindi. Multi-item order — response for each cancelled item.
**Tests:** COD Not Found, Hindi, multi-item.

### SOP 6: Cancelled COD — Delay

#### Q31: "I need to know why order 49908 got cancelled. I was waiting for it."
**Expected:** Bot calls `get_order_sop_response(order_id="49908")`.
**SOP response must include:** "regret to inform", "cancelled due to delay in dispatch due to unavoidable circumstances", "No refund is applicable as this was a cash on delivery order."
**Connect to CC:** Yes.
**Tests:** System cancellation (Delay) on COD — delay reason, no refund.
**DB data:** Order 49908 | Atharva Srivastava | atharvasrivastava166029@example.com | US Polo Crew Neck T-Shirt + Aptamil Sippy Cup

#### Q32: "Order 49908 cancel kyun hua? US Polo T-Shirt ka order tha mera."
**Expected:** Same SOP as Q31 in Hindi.
**Tests:** COD Delay cancellation, Hindi.

### SOP 7: Cancelled Prepaid — Customer Request (OCR) with Refund

#### Q33: "I cancelled order 49808. When will I get my refund?"
**Expected:** Bot calls `get_order_sop_response(order_id="49808")`.
**SOP response must include:** "cancelled as per your request", "refund of 6417 rupees has been initiated to original payment source", "may take up to 5 to 7 working days", "check the status of refund from My Refunds Section".
**Connect to CC:** No.
**Tests:** Prepaid OCR cancellation — refund amount, payment source, timeline.
**DB data:** Order 49808 | Nisha Tiwari | nishatiwari109829@example.com | Red Tape Formal Shoes - Maroon | Refund: Rs 6,416.51

#### Q34: "Order 49918 ka refund kab milega? Maine cancel kiya tha."
**Expected:** Same SOP as Q33 in Hindi. Refund of 115 rupees. Product: Himalaya Baby Wipes - Black.
**Tests:** Prepaid OCR cancellation, Hindi, smaller refund amount.
**DB data:** Order 49918 | Darsh Bhatia | darshbhatia7540@example.com | Refund: Rs 114.85

### SOP 8: Cancelled Prepaid — Not Found (Unavailability) with Refund

#### Q35: "My order 49829 was cancelled without my request. What about my money?"
**Expected:** Bot calls `get_order_sop_response(order_id="49829")`.
**SOP response must include:** "regret to inform", "cancelled due to unavailability", "tried to arrange the same", "sincerely apologize", "refund of 1220 rupees has been credited in FirstCry cash refund", "check the status of refund from Cash refund section in Cash in My Account Section."
**Connect to CC:** Yes.
**Tests:** Prepaid Not Found — apology, unavailability, refund to FirstCry cash, CC offered.
**DB data:** Order 49829 | Kriti Sharma | kritisharma40294@example.com | Pigeon Diaper Rash Cream - Red | Refund: Rs 1,220.11

#### Q36: "Order 49834 kyun cancel ho gaya? Under Armour Top order kiya tha. Refund kab milega?"
**Expected:** Same SOP as Q35 in Hindi. Refund of 3783 rupees. Product: Under Armour Compression Top - Yellow.
**Tests:** Prepaid Not Found, Hindi, refund amount.
**DB data:** Order 49834 | Shaurya Verma | shauryaverma46115@example.com | Refund: Rs 3,782.63

### Cross-Cutting: Email-Based Lookup → SOP

#### Q37: "I want to check my orders. My email is riya gupta 189206 at example dot com."
**Expected flow:**
1. Bot calls `get_customer_orders(identifier="riyagupta189206@example.com")` → finds Riya's orders including order 50006 (Processing, past TAT)
2. Bot summarizes orders
3. If customer asks about order 50006 → Bot calls `get_order_sop_response(order_id="50006")` → NDWT existing complaint response
**Tests:** Email lookup → SOP integration. Email parsing from voice ("at" → @, "dot" → .).

#### Q38: "Meri email hai tara rawat 99254 at example dot com. Mera order ka kya hua?"
**Expected:** Fetches Tara's orders → finds order 49944 (Cancelled COD Not Found) → SOP cancellation response with unavailability apology, no refund.
**Tests:** Email lookup → COD cancellation SOP, Hindi.

### Cross-Cutting: Connect to CC

#### Q39: "My order 49944 was cancelled. I want to talk to a real person about this."
**Expected:** Bot delivers the SOP cancellation response (COD Not Found), then when customer asks for agent:
Bot says: "I understand. Let me connect you with our customer care team. Thank you for your patience." Then ends the call.
**Tests:** connect_to_cc flag → verbal acknowledgment → graceful call end.

### Cross-Cutting: No-Input Handling

#### Q40: *(Stay silent for 45+ seconds after connecting)*
**Expected sequence:**
1. After ~15s silence: Bot asks "Can you hear me?" or similar
2. After ~15s more silence: Bot asks "Are you still there?"
3. After ~15s more silence: Bot says "I am not able to hear you, I am disconnecting the call and will call back again"
4. Call disconnects
**Tests:** UserIdleProcessor 3-retry escalation → disconnect. No-input handling per SOP.

---

## Notes for Demo

- **Customer profile**: Always select a customer profile before starting a call. The bot will greet by name and skip email prompts for all tools.
- **Stock disclosure**: Bot must NEVER reveal exact stock quantities (e.g. "60 units available") or warehouse names. Only say "in stock" or "out of stock".
- **Order queries vs stock**: When a customer asks about an order (status, items, delivery), the bot must NOT call check_stock. Only use order-related tools.
- **No email/phone prompts**: With a customer profile selected, the bot should NEVER ask for email or mobile number. It uses the profile email directly.
- **New orders get SOP defaults**: Newly placed orders have payment_mode=PREPAID, payment_status=Confirmed, dispatch_tat=NOW()+3 days. If someone immediately asks about a just-placed order, SOP returns "confirmed and will be dispatched within [date]."
- **Email pronunciation**: Bot should say "neha gupta thirty at example dot com", NOT "n-e-h-a-g-u-p-t-a-3-0"
- **Number pronunciation**: "Order five lakh" not "order 500000"
- **Language detection**: Start in English; if user switches to Hindi, bot should follow
- **Natural confirmation**: Bot should always confirm order details before calling `place_order`
- **SOP scenarios**: All 12 SOP scenarios have test data. Use the order IDs listed in the SOP questions above.
- **Reconnection**: After session timeout, clicking Connect again should work without page refresh
