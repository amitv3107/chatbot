"""
Single source of truth for e-commerce tool definitions.
"""

TOOL_DEFINITIONS = [
    {
        "name": "get_current_time",
        "description": "Get the current date and time.",
        "properties": {},
        "required": [],
    },
    {
        "name": "search_products",
        "description": "Search for products by name, category, or price range. IMPORTANT: Use SINGULAR keywords for better matching (e.g. 'crib' instead of 'cribs', 'jacket' instead of 'jackets').",
        "properties": {
            "query": {"type": "string", "description": "Search keywords in singular form (e.g. 'crib', 'stroller', 'shoe')"},
            "category": {"type": "string", "description": "Optional category keyword to filter by (partial match supported)"},
            "max_price": {"type": "number", "description": "Maximum price filter"},
        },
        "required": ["query"],
    },
    {
        "name": "get_product_details",
        "description": "Get full details for a specific product by its ID.",
        "properties": {
            "product_id": {"type": "string", "description": "The product ID"},
        },
        "required": ["product_id"],
    },
    {
        "name": "check_stock",
        "description": "Check real-time inventory and stock availability for a product. Returns quantity available across warehouses. Use this when customers ask about availability, stock, or whether an item can be delivered.",
        "properties": {
            "product_id": {"type": "string", "description": "The product ID to check"},
        },
        "required": ["product_id"],
    },
    {
        "name": "get_order_status",
        "description": "Get the current status of an order by order ID.",
        "properties": {
            "order_id": {"type": "string", "description": "The order ID to look up"},
        },
        "required": ["order_id"],
    },
    {
        "name": "get_customer_orders",
        "description": "Look up or track a customer's recent orders using their email address. Use this when a customer wants to track orders, check delivery status, or find their order history by providing their email.",
        "properties": {
            "identifier": {"type": "string", "description": "Customer email address (e.g. 'john@example.com')"},
        },
        "required": ["identifier"],
    },
    {
        "name": "get_categories",
        "description": "List all available product categories in the store.",
        "properties": {},
        "required": [],
    },
    {
        "name": "get_recommendations",
        "description": "Get top-rated product recommendations, optionally filtered by category or budget.",
        "properties": {
            "category": {"type": "string", "description": "Product category"},
            "budget": {"type": "number", "description": "Maximum price budget"},
        },
        "required": [],
    },
    {
        "name": "place_order",
        "description": "Place a new order for a customer. Requires the customer's email and a comma-separated list of product_id:quantity pairs. Always confirm the order details with the customer before calling this tool.",
        "properties": {
            "customer_email": {"type": "string", "description": "Customer's email address"},
            "items": {"type": "string", "description": "Comma-separated product_id:quantity pairs, e.g. '12345:2,67890:1'"},
        },
        "required": ["customer_email", "items"],
    },
    {
        "name": "get_order_sop_response",
        "description": "Get the exact customer service response for an order inquiry based on company SOPs. Call this AFTER getting order details via get_order_status or get_customer_orders. Returns the prescribed response text that you MUST deliver to the customer exactly as provided.",
        "properties": {
            "order_id": {"type": "string", "description": "The order ID to get the SOP response for"},
        },
        "required": ["order_id"],
    },
    {
        "name": "process_return",
        "description": "Process a return for a delivered order. Only delivered orders can be returned. Requires the customer's email and the order ID.",
        "properties": {
            "customer_email": {"type": "string", "description": "Customer's email address"},
            "order_id": {"type": "string", "description": "The order ID to return"},
            "reason": {"type": "string", "description": "Reason for the return"},
        },
        "required": ["customer_email", "order_id"],
    },
    {
        "name": "request_transfer",
        "description": "Request to transfer the customer to a human agent. Call this EVERY TIME the customer asks to speak to an agent, be transferred, or requests customer care. Pass eligible=true if the last SOP response had connect_to_cc=true, or eligible=false if connect_to_cc was false or no SOP was checked. The tool returns whether to transfer or deflect — follow its instruction exactly.",
        "properties": {
            "eligible": {
                "type": "boolean",
                "description": "true if the last SOP response had connect_to_cc=true, false otherwise",
            },
        },
        "required": ["eligible"],
    },
    {
        "name": "end_session",
        "description": "End the current session and disconnect. Use this when the customer indicates they are done or wants to end the conversation.",
        "properties": {},
        "required": [],
    },
]


def get_pipecat_tools(exclude=None):
    """Convert tool definitions to Pipecat ToolsSchema format (used by agent_live.py)."""
    from pipecat.adapters.schemas.function_schema import FunctionSchema
    from pipecat.adapters.schemas.tools_schema import ToolsSchema

    exclude = exclude or set()
    return ToolsSchema(standard_tools=[
        FunctionSchema(
            name=t["name"],
            description=t["description"],
            properties=t["properties"],
            required=t["required"],
        )
        for t in TOOL_DEFINITIONS
        if t["name"] not in exclude
    ])
