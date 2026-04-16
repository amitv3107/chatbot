"""Generate synthetic data for voicebot-db.

Targets:
  - 200,000 users
  - 100,000 products (including baby/kids/FirstCry-style)
  - 1,000,000 orders + order_items

Usage:
    cloud-sql-proxy "voicebot-pipecat-007:asia-south1:voicebot-db" --port=5435
    python infra/generate_synthetic_data.py
"""

import hashlib
import io
import random
import time
from datetime import datetime, timedelta

import psycopg2

DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 5435,
    "dbname": "ecommerce",
    "user": "postgres",
    "password": "voicebot_admin_password",
}

BATCH_SIZE = 10_000

# ── Product catalog definition ──────────────────────────────────────────────

PRODUCT_CATALOG = {
    # Existing fashion categories (expanded)
    "Tops & Tees": {
        "department": ["Men", "Women"],
        "brands": ["Calvin Klein", "Tommy Hilfiger", "Levi's", "H&M", "Zara", "Nike", "Adidas", "Puma", "US Polo", "Allen Solly", "Van Heusen", "Peter England", "Jack & Jones", "Benetton", "Wrangler"],
        "templates": ["{} Crew Neck T-Shirt", "{} V-Neck Tee", "{} Polo Shirt", "{} Graphic Tee", "{} Henley T-Shirt", "{} Printed T-Shirt", "{} Striped Polo", "{} Slim Fit T-Shirt", "{} Oversized Tee", "{} Cotton T-Shirt"],
        "price_range": (299, 2499),
    },
    "Jeans": {
        "department": ["Men", "Women"],
        "brands": ["Levi's", "Wrangler", "Lee", "Pepe Jeans", "Calvin Klein", "Diesel", "Gap", "H&M", "Zara", "Flying Machine", "Spykar", "Mufti"],
        "templates": ["{} Slim Fit Jeans", "{} Skinny Jeans", "{} Straight Fit Jeans", "{} Bootcut Jeans", "{} Ripped Jeans", "{} High-Rise Jeans", "{} Distressed Jeans", "{} Tapered Jeans"],
        "price_range": (799, 5999),
    },
    "Dresses": {
        "department": ["Women"],
        "brands": ["Zara", "H&M", "Vero Moda", "Forever 21", "Mango", "FabIndia", "Global Desi", "W", "Biba", "Aurelia", "AND", "Only"],
        "templates": ["{} Maxi Dress", "{} Midi Dress", "{} A-Line Dress", "{} Bodycon Dress", "{} Wrap Dress", "{} Shirt Dress", "{} Floral Dress", "{} Evening Gown", "{} Casual Dress", "{} Fit & Flare Dress"],
        "price_range": (599, 4999),
    },
    "Shorts": {
        "department": ["Men", "Women"],
        "brands": ["Nike", "Adidas", "Puma", "H&M", "Zara", "US Polo", "Gap", "Levi's"],
        "templates": ["{} Cargo Shorts", "{} Chino Shorts", "{} Denim Shorts", "{} Running Shorts", "{} Board Shorts", "{} Cotton Shorts"],
        "price_range": (399, 1999),
    },
    "Sweaters": {
        "department": ["Men", "Women"],
        "brands": ["H&M", "Zara", "Gap", "Tommy Hilfiger", "Calvin Klein", "Monte Carlo", "Raymond", "Park Avenue"],
        "templates": ["{} Pullover Sweater", "{} Cardigan", "{} Cable Knit Sweater", "{} Turtleneck Sweater", "{} V-Neck Sweater", "{} Wool Blend Sweater"],
        "price_range": (799, 3999),
    },
    "Fashion Hoodies & Sweatshirts": {
        "department": ["Men", "Women"],
        "brands": ["Nike", "Adidas", "Puma", "Champion", "H&M", "Zara", "Under Armour", "Superdry", "Tommy Hilfiger"],
        "templates": ["{} Pullover Hoodie", "{} Zip-Up Hoodie", "{} Fleece Sweatshirt", "{} Oversized Hoodie", "{} Graphic Hoodie", "{} Crewneck Sweatshirt"],
        "price_range": (999, 4999),
    },
    "Accessories": {
        "department": ["Men", "Women"],
        "brands": ["Fossil", "Titan", "Fastrack", "Ray-Ban", "Wildcraft", "Lavie", "Baggit", "Hidesign", "Tommy Hilfiger", "Michael Kors"],
        "templates": ["{} Leather Belt", "{} Sunglasses", "{} Analog Watch", "{} Wallet", "{} Scarf", "{} Hat", "{} Backpack", "{} Crossbody Bag", "{} Tote Bag", "{} Laptop Bag"],
        "price_range": (299, 9999),
    },
    "Outerwear & Coats": {
        "department": ["Men", "Women"],
        "brands": ["Columbia", "The North Face", "Wildcraft", "Puma", "Nike", "Adidas", "Monte Carlo", "Woodland"],
        "templates": ["{} Winter Jacket", "{} Puffer Jacket", "{} Windbreaker", "{} Trench Coat", "{} Bomber Jacket", "{} Parka", "{} Fleece Jacket"],
        "price_range": (1499, 12999),
    },
    "Active": {
        "department": ["Men", "Women"],
        "brands": ["Nike", "Adidas", "Puma", "Under Armour", "Reebok", "ASICS", "New Balance", "Decathlon", "HRX"],
        "templates": ["{} Running Tights", "{} Sports Bra", "{} Athletic Tank", "{} Yoga Pants", "{} Training Shorts", "{} Compression Top", "{} Track Pants"],
        "price_range": (599, 4999),
    },
    "Swim": {
        "department": ["Men", "Women"],
        "brands": ["Speedo", "Arena", "Nike", "Adidas", "TYR"],
        "templates": ["{} Swim Trunks", "{} One-Piece Swimsuit", "{} Bikini Set", "{} Swim Jammers", "{} Board Shorts", "{} Rash Guard"],
        "price_range": (499, 3499),
    },
    "Intimates": {
        "department": ["Women"],
        "brands": ["Victoria's Secret", "Calvin Klein", "Triumph", "Jockey", "Clovia", "Zivame", "Amante", "Enamor"],
        "templates": ["{} T-Shirt Bra", "{} Sports Bra", "{} Lace Bralette", "{} Hipster Panty", "{} Bikini Brief", "{} Camisole"],
        "price_range": (199, 2499),
    },
    "Underwear": {
        "department": ["Men"],
        "brands": ["Jockey", "Calvin Klein", "Hanes", "DKNY", "US Polo", "Lux Cozi", "Rupa", "Van Heusen"],
        "templates": ["{} Boxer Briefs", "{} Trunks", "{} Briefs", "{} Cotton Vest", "{} Thermal Set"],
        "price_range": (199, 1499),
    },
    "Sleep & Lounge": {
        "department": ["Men", "Women"],
        "brands": ["Jockey", "Marks & Spencer", "H&M", "Clovia", "Zivame", "Wunderlove"],
        "templates": ["{} Pajama Set", "{} Night Suit", "{} Lounge Pants", "{} Sleep Shirt", "{} Robe", "{} Night Dress"],
        "price_range": (399, 2499),
    },
    "Socks": {
        "department": ["Men", "Women"],
        "brands": ["Jockey", "Hanes", "Nike", "Adidas", "Puma", "Bombay Dyeing", "Balenzia"],
        "templates": ["{} Ankle Socks Pack", "{} Crew Socks", "{} No-Show Socks", "{} Sports Socks", "{} Woolen Socks", "{} Cotton Socks Pack"],
        "price_range": (149, 799),
    },
    "Pants": {
        "department": ["Men", "Women"],
        "brands": ["Allen Solly", "Van Heusen", "Peter England", "Arrow", "Raymond", "H&M", "Zara", "Dockers"],
        "templates": ["{} Chinos", "{} Formal Trousers", "{} Cargo Pants", "{} Joggers", "{} Pleated Pants", "{} Linen Pants"],
        "price_range": (699, 3999),
    },
    "Leggings": {
        "department": ["Women"],
        "brands": ["Nike", "Adidas", "Puma", "Lululemon", "HRX", "H&M", "Zara", "W"],
        "templates": ["{} High-Waist Leggings", "{} Ankle-Length Leggings", "{} Printed Leggings", "{} Churidar Leggings", "{} Jeggings", "{} Fleece-Lined Leggings"],
        "price_range": (299, 2499),
    },
    "Skirts": {
        "department": ["Women"],
        "brands": ["H&M", "Zara", "Vero Moda", "Forever 21", "Mango", "FabIndia"],
        "templates": ["{} A-Line Skirt", "{} Pencil Skirt", "{} Pleated Skirt", "{} Midi Skirt", "{} Denim Skirt", "{} Wrap Skirt"],
        "price_range": (499, 2999),
    },
    "Blazers & Jackets": {
        "department": ["Men", "Women"],
        "brands": ["Raymond", "Van Heusen", "Arrow", "Park Avenue", "Zara", "H&M", "Mango", "Allen Solly"],
        "templates": ["{} Single-Breasted Blazer", "{} Double-Breasted Blazer", "{} Casual Jacket", "{} Linen Blazer", "{} Slim Fit Blazer"],
        "price_range": (1999, 9999),
    },
    "Suits & Sport Coats": {
        "department": ["Men"],
        "brands": ["Raymond", "Van Heusen", "Arrow", "Park Avenue", "Louis Philippe", "Blackberrys"],
        "templates": ["{} Two-Piece Suit", "{} Three-Piece Suit", "{} Sport Coat", "{} Tuxedo", "{} Bandhgala Suit"],
        "price_range": (3999, 24999),
    },
    "Maternity": {
        "department": ["Women"],
        "brands": ["Motherhood Maternity", "H&M Mama", "Zara", "Nejo", "MomToBe", "Morph Maternity"],
        "templates": ["{} Maternity Top", "{} Maternity Dress", "{} Maternity Jeans", "{} Nursing Top", "{} Maternity Leggings", "{} Maternity Kurta"],
        "price_range": (499, 2999),
    },
    # ── Baby & Kids (FirstCry-style) ──
    "Baby Care": {
        "department": ["Kids"],
        "brands": ["Pampers", "Huggies", "MamyPoko", "Himalaya", "Johnson's Baby", "Chicco", "Pigeon", "Sebamed", "Mamaearth", "Cetaphil Baby", "Mothercare"],
        "templates": ["{} Baby Diapers Pack", "{} Baby Wipes", "{} Baby Lotion", "{} Baby Shampoo", "{} Baby Oil", "{} Diaper Rash Cream", "{} Baby Powder", "{} Baby Soap", "{} Baby Body Wash", "{} Baby Sunscreen"],
        "price_range": (99, 1999),
    },
    "Baby Food & Feeding": {
        "department": ["Kids"],
        "brands": ["Cerelac", "Enfamil", "Similac", "Aptamil", "Gerber", "Nestle", "Heinz", "Horlicks Junior", "PediaSure", "Hipp"],
        "templates": ["{} Baby Cereal", "{} Infant Formula", "{} Baby Food Jar", "{} Feeding Bottle", "{} Sippy Cup", "{} Breast Pump", "{} Baby Bowl Set", "{} Teether", "{} Sterilizer", "{} Bottle Warmer"],
        "price_range": (149, 4999),
    },
    "Baby Clothing": {
        "department": ["Kids"],
        "brands": ["Carter's", "Mothercare", "H&M Kids", "Marks & Spencer", "FirstCry", "Babyhug", "Chicco", "Zero", "Cucumber", "Mee Mee"],
        "templates": ["{} Baby Romper", "{} Baby Onesie", "{} Baby Bodysuit", "{} Newborn Set", "{} Baby T-Shirt", "{} Baby Dress", "{} Baby Pajama Set", "{} Baby Booties", "{} Baby Cap", "{} Baby Mittens Set"],
        "price_range": (149, 1499),
    },
    "Kids Clothing": {
        "department": ["Kids"],
        "brands": ["H&M Kids", "Zara Kids", "Carter's", "Marks & Spencer", "Max Kids", "UCB Kids", "US Polo Kids", "GAP Kids", "Allen Solly Junior", "Gini & Jony"],
        "templates": ["{} Kids T-Shirt", "{} Kids Jeans", "{} Kids Dress", "{} Kids Shorts", "{} Kids Hoodie", "{} Kids Jacket", "{} Kids Ethnic Wear", "{} Kids Kurta Set", "{} Kids Party Dress", "{} Kids School Uniform"],
        "price_range": (249, 2499),
    },
    "Baby Gear": {
        "department": ["Kids"],
        "brands": ["Chicco", "Graco", "Joie", "LuvLap", "R for Rabbit", "Mee Mee", "Fisher-Price", "Babyhug", "Mothercare", "Maxi-Cosi"],
        "templates": ["{} Baby Stroller", "{} Car Seat", "{} Baby Carrier", "{} Baby Walker", "{} Baby Bouncer", "{} High Chair", "{} Baby Crib", "{} Play Mat", "{} Baby Swing", "{} Diaper Bag"],
        "price_range": (999, 24999),
    },
    "Toys & Games": {
        "department": ["Kids"],
        "brands": ["Fisher-Price", "LEGO", "Hot Wheels", "Barbie", "Funskool", "Hasbro", "Nerf", "Disney", "Peppa Pig", "PlayDoh", "V-Tech"],
        "templates": ["{} Building Blocks Set", "{} Action Figure", "{} Doll Set", "{} Board Game", "{} Remote Control Car", "{} Puzzle Set", "{} Stuffed Toy", "{} Musical Toy", "{} Educational Toy", "{} Ride-On Toy"],
        "price_range": (199, 4999),
    },
    "Kids Footwear": {
        "department": ["Kids"],
        "brands": ["Crocs", "Skechers Kids", "Nike Kids", "Adidas Kids", "Puma Kids", "Khadim's", "Liberty", "Walkaroo", "Campus"],
        "templates": ["{} Kids Sneakers", "{} Kids Sandals", "{} Baby First Walkers", "{} Kids School Shoes", "{} Kids Flip Flops", "{} Kids Rain Boots", "{} Kids Sports Shoes"],
        "price_range": (299, 2999),
    },
    "Nursery & Decor": {
        "department": ["Kids"],
        "brands": ["Babyhug", "Mothercare", "Fisher-Price", "Mee Mee", "R for Rabbit", "IKEA"],
        "templates": ["{} Crib Bedding Set", "{} Baby Blanket", "{} Nursery Mobile", "{} Wall Decals", "{} Baby Pillow", "{} Mosquito Net", "{} Baby Mattress", "{} Night Lamp"],
        "price_range": (299, 5999),
    },
    # ── Indian Ethnic ──
    "Ethnic Wear": {
        "department": ["Men", "Women"],
        "brands": ["FabIndia", "Biba", "W", "Manyavar", "Raymond", "Peter England", "Soch", "Aurelia", "Global Desi", "Libas"],
        "templates": ["{} Kurta", "{} Kurta Set", "{} Ethnic Jacket", "{} Sherwani", "{} Salwar Suit", "{} Anarkali Suit", "{} Saree", "{} Lehenga", "{} Churidar Set", "{} Palazzo Suit"],
        "price_range": (599, 14999),
    },
    # ── Footwear ──
    "Footwear": {
        "department": ["Men", "Women"],
        "brands": ["Nike", "Adidas", "Puma", "Reebok", "Woodland", "Bata", "Liberty", "Red Tape", "Skechers", "Crocs", "Clarks", "Hush Puppies"],
        "templates": ["{} Running Shoes", "{} Casual Sneakers", "{} Formal Shoes", "{} Sandals", "{} Flip Flops", "{} Loafers", "{} Boots", "{} Sports Shoes", "{} Heels", "{} Flats"],
        "price_range": (399, 9999),
    },
}

# Indian names
FIRST_NAMES_M = ["Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna", "Ishaan", "Shaurya", "Atharva", "Advik", "Pranav", "Advaith", "Dhruv", "Kabir", "Ritvik", "Aarush", "Kian", "Darsh", "Samar", "Rohan", "Raj", "Amit", "Vikram", "Suresh", "Rahul", "Deepak", "Anand", "Mohit", "Nikhil", "Kunal", "Sahil", "Gaurav", "Manish", "Varun", "Siddharth", "Kartik", "Yash", "Harsh", "Akash", "Prateek", "Piyush", "Aman", "Ravi", "Ajay", "Vijay", "Sanjay", "Manoj"]
FIRST_NAMES_F = ["Aanya", "Saanvi", "Aadhya", "Aaradhya", "Ananya", "Pari", "Anika", "Navya", "Diya", "Myra", "Sara", "Ira", "Prisha", "Ahana", "Riya", "Siya", "Ishita", "Kavya", "Tara", "Anvi", "Priya", "Neha", "Pooja", "Shreya", "Divya", "Meera", "Anjali", "Nisha", "Swati", "Komal", "Sonali", "Rashmi", "Pallavi", "Isha", "Tanvi", "Sneha", "Aishwarya", "Deepika", "Simran", "Sakshi", "Ritika", "Mansi", "Kriti", "Aditi", "Sonal", "Preeti", "Bharti", "Jyoti", "Lata", "Rekha"]
LAST_NAMES = ["Sharma", "Verma", "Gupta", "Singh", "Kumar", "Patel", "Reddy", "Rao", "Nair", "Menon", "Iyer", "Iyengar", "Joshi", "Deshmukh", "Patil", "Kulkarni", "Chowdhury", "Banerjee", "Mukherjee", "Chatterjee", "Das", "Sen", "Bose", "Ghosh", "Dutta", "Mishra", "Pandey", "Tiwari", "Dubey", "Srivastava", "Saxena", "Agarwal", "Jain", "Mehta", "Shah", "Gandhi", "Thakur", "Chauhan", "Yadav", "Rawat", "Malhotra", "Kapoor", "Khanna", "Chopra", "Arora", "Sethi", "Bhatia", "Kohli", "Bajaj", "Mahajan"]

INDIAN_CITIES = [
    ("Mumbai", "Maharashtra", 19.076, 72.8777),
    ("Delhi", "Delhi", 28.7041, 77.1025),
    ("Bangalore", "Karnataka", 12.9716, 77.5946),
    ("Hyderabad", "Telangana", 17.385, 78.4867),
    ("Chennai", "Tamil Nadu", 13.0827, 80.2707),
    ("Kolkata", "West Bengal", 22.5726, 88.3639),
    ("Pune", "Maharashtra", 18.5204, 73.8567),
    ("Ahmedabad", "Gujarat", 23.0225, 72.5714),
    ("Jaipur", "Rajasthan", 26.9124, 75.7873),
    ("Lucknow", "Uttar Pradesh", 26.8467, 80.9462),
    ("Chandigarh", "Chandigarh", 30.7333, 76.7794),
    ("Indore", "Madhya Pradesh", 22.7196, 75.8577),
    ("Bhopal", "Madhya Pradesh", 23.2599, 77.4126),
    ("Nagpur", "Maharashtra", 21.1458, 79.0882),
    ("Coimbatore", "Tamil Nadu", 11.0168, 76.9558),
    ("Kochi", "Kerala", 9.9312, 76.2673),
    ("Patna", "Bihar", 25.6093, 85.1376),
    ("Guwahati", "Assam", 26.1445, 91.7362),
    ("Surat", "Gujarat", 21.1702, 72.8311),
    ("Vadodara", "Gujarat", 22.3072, 73.1812),
    ("Thiruvananthapuram", "Kerala", 8.5241, 76.9366),
    ("Visakhapatnam", "Andhra Pradesh", 17.6868, 83.2185),
    ("Noida", "Uttar Pradesh", 28.5355, 77.391),
    ("Gurgaon", "Haryana", 28.4595, 77.0266),
    ("Dehradun", "Uttarakhand", 30.3165, 78.0322),
]

TRAFFIC_SOURCES = ["Search", "Organic", "Facebook", "Email", "Display", "Instagram", "YouTube", "Referral"]
ORDER_STATUSES = ["Complete", "Shipped", "Processing", "Cancelled", "Returned"]
ORDER_STATUS_WEIGHTS = [35, 30, 20, 10, 5]  # percent

COLORS = ["Black", "White", "Blue", "Red", "Green", "Grey", "Navy", "Pink", "Yellow", "Brown", "Beige", "Maroon", "Purple", "Orange", "Teal", "Olive"]


def generate_sku():
    return hashlib.md5(str(random.random()).encode()).hexdigest()[:32].upper()


def copy_rows(cur, table, columns, rows, label=""):
    """Bulk load using COPY FROM with StringIO — fastest for Postgres."""
    buf = io.StringIO()
    for row in rows:
        line = "\t".join("\\N" if v is None else str(v).replace("\t", " ").replace("\n", " ").replace("\\", "\\\\") for v in row)
        buf.write(line + "\n")
    buf.seek(0)
    cur.copy_from(buf, table, columns=columns, null="\\N")
    if label:
        print(f"  {label}")


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    conn.autocommit = False
    cur = conn.cursor()

    # ── Clear existing data ──
    print("Clearing existing data...")
    cur.execute("TRUNCATE order_items, orders, products, users RESTART IDENTITY CASCADE;")
    conn.commit()
    print("  Done")

    # ── Generate Products (100,000) ──
    print("\nGenerating 100,000 products...")
    categories = list(PRODUCT_CATALOG.keys())
    cat_weights = [10 if "Baby" in c or "Kids" in c or "Toys" in c or "Nursery" in c else 5 if "Ethnic" in c or "Footwear" in c else 3 for c in categories]

    product_rows = []
    product_ids = []
    product_prices = {}  # id -> retail_price

    for i in range(1, 100_001):
        cat = random.choices(categories, weights=cat_weights, k=1)[0]
        info = PRODUCT_CATALOG[cat]
        brand = random.choice(info["brands"])
        dept = random.choice(info["department"])
        template = random.choice(info["templates"])
        color = random.choice(COLORS)
        name = template.format(brand) + f" - {color}"
        lo, hi = info["price_range"]
        retail_price = round(random.uniform(lo, hi), 2)
        cost = round(retail_price * random.uniform(0.3, 0.7), 2)
        sku = generate_sku()
        dc_id = random.randint(1, 10)

        product_rows.append((i, cost, cat, name, brand, retail_price, dept, sku, dc_id))
        product_ids.append(i)
        product_prices[i] = retail_price

    # Insert products in batches
    columns_products = ("id", "cost", "category", "name", "brand", "retail_price", "department", "sku", "distribution_center_id")
    for b in range(0, len(product_rows), BATCH_SIZE):
        batch = product_rows[b:b + BATCH_SIZE]
        copy_rows(cur, "products", columns_products, batch, f"Products: {min(b + BATCH_SIZE, len(product_rows)):,}/{len(product_rows):,}")
    conn.commit()
    print(f"  Inserted {len(product_rows):,} products")

    # ── Generate Users (200,000) ──
    print("\nGenerating 200,000 users...")
    user_ids = list(range(1, 200_001))

    columns_users = ("id", "first_name", "last_name", "email", "age", "gender", "state", "street_address", "postal_code", "city", "country", "latitude", "longitude", "traffic_source", "created_at")

    user_batch = []
    for uid in user_ids:
        gender = random.choice(["M", "F"])
        first = random.choice(FIRST_NAMES_M if gender == "M" else FIRST_NAMES_F)
        last = random.choice(LAST_NAMES)
        email = f"{first.lower()}{last.lower()}{uid}@example.com"
        age = random.randint(18, 65)
        city, state, lat, lon = random.choice(INDIAN_CITIES)
        lat += random.uniform(-0.05, 0.05)
        lon += random.uniform(-0.05, 0.05)
        postal = f"{random.randint(100000, 999999)}"
        street = f"{random.randint(1, 999)} {random.choice(['MG Road', 'Station Road', 'Ring Road', 'Park Street', 'Church Street', 'Lake Road', 'Hill Road', 'Link Road', 'Main Street', 'Gandhi Nagar', 'Nehru Place', 'Sector ' + str(random.randint(1,99))])}"
        traffic = random.choices(TRAFFIC_SOURCES, weights=[35, 15, 12, 10, 8, 10, 5, 5], k=1)[0]
        created = datetime(2022, 1, 1) + timedelta(days=random.randint(0, 1400), hours=random.randint(0, 23), minutes=random.randint(0, 59))

        user_batch.append((uid, first, last, email, age, gender, state, street, postal, city, "India", round(lat, 6), round(lon, 6), traffic, created.strftime("%Y-%m-%d %H:%M:%S")))

        if len(user_batch) >= BATCH_SIZE:
            copy_rows(cur, "users", columns_users, user_batch, f"Users: {uid:,}/200,000")
            user_batch = []

    if user_batch:
        copy_rows(cur, "users", columns_users, user_batch, f"Users: 200,000/200,000")
    conn.commit()
    print("  Inserted 200,000 users")

    # ── Generate Orders (1,000,000) + Order Items ──
    print("\nGenerating 1,000,000 orders + order_items...")
    columns_orders = ("order_id", "user_id", "status", "gender", "created_at", "returned_at", "shipped_at", "delivered_at", "num_of_item")
    columns_items = ("id", "order_id", "user_id", "product_id", "inventory_item_id", "status", "created_at", "shipped_at", "delivered_at", "returned_at", "sale_price")

    order_batch = []
    item_batch = []
    item_id = 1
    t0 = time.time()

    for oid in range(1, 1_000_001):
        uid = random.choice(user_ids)
        gender = random.choice(["M", "F"])
        status = random.choices(ORDER_STATUSES, weights=ORDER_STATUS_WEIGHTS, k=1)[0]
        created = datetime(2023, 1, 1) + timedelta(days=random.randint(0, 1050), hours=random.randint(0, 23), minutes=random.randint(0, 59))
        num_items = random.choices([1, 2, 3, 4], weights=[50, 30, 15, 5], k=1)[0]

        shipped_at = None
        delivered_at = None
        returned_at = None

        if status in ("Shipped", "Complete", "Returned"):
            shipped_at = (created + timedelta(hours=random.randint(2, 72))).strftime("%Y-%m-%d %H:%M:%S")
        if status in ("Complete", "Returned"):
            delivered_at = (created + timedelta(days=random.randint(2, 10))).strftime("%Y-%m-%d %H:%M:%S")
        if status == "Returned":
            returned_at = (created + timedelta(days=random.randint(5, 30))).strftime("%Y-%m-%d %H:%M:%S")

        order_batch.append((oid, uid, status, gender, created.strftime("%Y-%m-%d %H:%M:%S"), returned_at, shipped_at, delivered_at, num_items))

        # Generate order_items
        for _ in range(num_items):
            pid = random.choice(product_ids)
            price = product_prices[pid]
            sale_price = round(price * random.uniform(0.6, 1.0), 2)  # discount
            inv_id = random.randint(1, 500_000)

            item_status = status
            item_shipped = shipped_at
            item_delivered = delivered_at
            item_returned = returned_at

            item_batch.append((item_id, oid, uid, pid, inv_id, item_status, created.strftime("%Y-%m-%d %H:%M:%S"), item_shipped, item_delivered, item_returned, sale_price))
            item_id += 1

        if len(order_batch) >= BATCH_SIZE:
            copy_rows(cur, "orders", columns_orders, order_batch)
            order_batch = []

        if len(item_batch) >= BATCH_SIZE:
            copy_rows(cur, "order_items", columns_items, item_batch)
            item_batch = []

        if oid % 100_000 == 0:
            conn.commit()
            elapsed = time.time() - t0
            rate = oid / elapsed
            print(f"  Orders: {oid:,}/1,000,000  Items: {item_id - 1:,}  ({rate:.0f} orders/sec)")

    # Flush remaining
    if order_batch:
        copy_rows(cur, "orders", columns_orders, order_batch)
    if item_batch:
        copy_rows(cur, "order_items", columns_items, item_batch)
    conn.commit()

    total_items = item_id - 1
    elapsed = time.time() - t0
    print(f"  Inserted 1,000,000 orders + {total_items:,} order_items in {elapsed:.1f}s")

    # No sequences to reset — IDs are plain int8, not serial

    # ── Verify ──
    print("\n=== Verification ===")
    for table, id_col in [("products", "id"), ("users", "id"), ("orders", "order_id"), ("order_items", "id")]:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        print(f"  {table}: {cur.fetchone()[0]:,}")

    cur.execute("SELECT category, COUNT(*) FROM products GROUP BY category ORDER BY COUNT(*) DESC LIMIT 10")
    print("\nTop product categories:")
    for cat, cnt in cur.fetchall():
        print(f"  {cat}: {cnt:,}")

    cur.execute("SELECT status, COUNT(*) FROM orders GROUP BY status ORDER BY COUNT(*) DESC")
    print("\nOrder statuses:")
    for s, c in cur.fetchall():
        print(f"  {s}: {c:,}")

    cur.close()
    conn.close()
    print("\nDone!")


if __name__ == "__main__":
    main()
