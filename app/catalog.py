"""The demo store's catalog: 100 products, 8 suppliers, 3 competitors. All names are made up."""

from typing import NamedTuple

COMPETITORS = ("Brightcart", "Dealhopper", "Marlow & Co")


class Category(NamedTuple):
    name: str
    code: str
    supplier: str
    lead_days: int
    price_sensitivity: float  # used by the simulator only: how hard sales drop when a competitor is cheaper
    weekday_pattern: tuple  # used by the simulator only: Monday to Sunday
    products: tuple  # (name, price, cost, units sold on a typical day, pack size)


EVENINGS_AND_WEEKENDS = (1.00, 0.92, 0.90, 0.94, 1.00, 1.10, 1.14)
WORKING_WEEK = (1.28, 1.22, 1.16, 1.10, 0.94, 0.62, 0.68)
MOSTLY_WEEKENDS = (0.90, 0.84, 0.86, 0.94, 1.08, 1.24, 1.14)

CATEGORIES = (
    Category(
        "Kitchen",
        "KIT",
        "Harbor Trading",
        7,
        2.2,
        EVENINGS_AND_WEEKENDS,
        (
            ("Chef's Knife, 8 in", 39.99, 17.50, 4.0, 12),
            ("Cast Iron Skillet, 10 in", 34.99, 16.20, 5.5, 6),
            ("Bamboo Cutting Board", 22.99, 9.10, 6.5, 12),
            ("Glass Storage Set", 29.99, 14.00, 7.0, 8),
            ("Pour-Over Coffee Maker", 27.99, 11.80, 4.5, 12),
            ("Electric Kettle, 1.7 L", 44.99, 24.50, 6.0, 6),
            ("Silicone Spatula Set", 14.99, 5.20, 8.0, 24),
            ("Digital Kitchen Scale", 19.99, 9.40, 9.0, 20),
            ("French Press, 1 L", 26.99, 11.90, 5.0, 12),
            ("Mixing Bowl Set", 32.99, 15.80, 4.0, 6),
            ("Salad Spinner", 24.99, 11.60, 2.5, 8),
            ("Insulated Travel Mug", 23.99, 9.80, 11.0, 24),
            ("Beeswax Food Wraps", 17.99, 6.90, 5.0, 24),
        ),
    ),
    Category(
        "Home",
        "HOM",
        "Northline Home",
        9,
        1.8,
        EVENINGS_AND_WEEKENDS,
        (
            ("LED Desk Lamp", 36.99, 17.90, 6.0, 8),
            ("Throw Blanket", 34.99, 15.20, 5.5, 10),
            ("Blackout Curtains", 42.99, 21.00, 4.0, 8),
            ("Scented Candle Trio", 21.99, 8.30, 8.5, 18),
            ("Memory Foam Pillow", 39.99, 19.60, 6.5, 8),
            ("Shower Caddy", 25.99, 11.70, 3.5, 12),
            ("Cotton Bath Towels, 4-Pack", 44.99, 23.40, 5.0, 6),
            ("Laundry Hamper", 28.99, 13.20, 3.0, 6),
            ("Wall Clock", 26.99, 11.40, 2.5, 12),
            ("Picture Frame Set", 31.99, 13.90, 3.5, 8),
            ("Velvet Hangers, 50-Pack", 27.99, 13.60, 6.0, 5),
            ("Door Draft Stopper", 15.99, 6.10, 4.0, 20),
            ("Ultrasonic Humidifier", 49.99, 26.80, 5.5, 4),
        ),
    ),
    Category(
        "Fitness",
        "FIT",
        "Pinecrest Supply",
        8,
        2.6,
        EVENINGS_AND_WEEKENDS,
        (
            ("Yoga Mat, 6 mm", 29.99, 12.40, 10.0, 12),
            ("Resistance Band Set", 24.99, 8.90, 12.0, 24),
            ("Foam Roller", 22.99, 9.30, 7.0, 12),
            ("Adjustable Dumbbell, 20 kg", 129.99, 82.00, 2.5, 2),
            ("Speed Jump Rope", 13.99, 4.40, 8.5, 30),
            ("Kettlebell, 12 kg", 44.99, 25.30, 3.5, 4),
            ("Doorway Pull-Up Bar", 34.99, 17.10, 4.5, 6),
            ("Ab Wheel", 18.99, 7.20, 4.0, 16),
            ("Exercise Ball, 65 cm", 24.99, 10.10, 4.0, 10),
            ("Massage Gun", 89.99, 48.50, 5.0, 6),
            ("Ankle Weights, Pair", 27.99, 13.00, 3.0, 8),
            ("Cooling Gym Towels, 4-Pack", 16.99, 6.00, 6.0, 24),
        ),
    ),
    Category(
        "Electronics",
        "ELE",
        "Volta Components",
        12,
        3.2,
        EVENINGS_AND_WEEKENDS,
        (
            ("Wireless Mouse", 24.99, 11.20, 16.0, 20),
            ("USB-C Hub, 7-in-1", 39.99, 19.80, 11.0, 20),
            ("Mechanical Keyboard", 79.99, 45.00, 7.0, 8),
            ("Bluetooth Speaker", 54.99, 30.20, 8.0, 10),
            ("Phone Stand", 14.99, 4.90, 14.0, 40),
            ("USB-C Charger, 65 W", 34.99, 17.20, 13.0, 25),
            ("Power Bank, 20,000 mAh", 42.99, 23.10, 10.0, 16),
            ("Webcam, 1080p", 49.99, 26.50, 6.0, 12),
            ("Wireless Earbuds", 59.99, 33.80, 14.0, 20),
            ("HDMI Cable, 2 m", 11.99, 3.60, 13.0, 50),
            ("Aluminium Laptop Stand", 37.99, 18.40, 8.5, 10),
            ("Smart Plug, 2-Pack", 22.99, 11.30, 9.5, 24),
            ("Cable Organizer Kit", 16.99, 5.80, 7.5, 30),
        ),
    ),
    Category(
        "Office",
        "OFF",
        "Paperwing Stationery",
        4,
        1.6,
        WORKING_WEEK,
        (
            ("Gel Pens, 12-Pack", 12.99, 4.80, 15.0, 36),
            ("Dotted Notebook, A5", 16.99, 6.40, 12.0, 24),
            ("Desk Organizer", 26.99, 12.00, 4.0, 8),
            ("Sticky Notes, 24-Pack", 14.99, 5.90, 9.5, 24),
            ("Heavy-Duty Stapler", 19.99, 8.80, 2.5, 12),
            ("Magnetic Whiteboard", 38.99, 20.10, 2.5, 4),
            ("Stackable Letter Trays", 23.99, 10.90, 3.0, 8),
            ("Felt Desk Mat", 28.99, 11.60, 6.5, 12),
            ("Label Maker", 44.99, 24.70, 3.5, 6),
            ("Monitor Riser", 35.99, 17.50, 5.0, 6),
            ("Weekly Planner Pad", 11.99, 3.90, 8.0, 40),
            ("Document Shredder", 64.99, 38.60, 2.0, 2),
        ),
    ),
    Category(
        "Pets",
        "PET",
        "Tailwag Wholesale",
        5,
        2.0,
        EVENINGS_AND_WEEKENDS,
        (
            ("Orthopedic Dog Bed", 69.99, 36.40, 4.0, 3),
            ("Cat Scratching Post", 36.99, 17.80, 4.5, 4),
            ("Slow-Feeder Bowl", 15.99, 5.90, 7.0, 24),
            ("Retractable Leash", 22.99, 9.70, 6.0, 16),
            ("Cat Litter Mat", 24.99, 10.40, 4.5, 12),
            ("Dog Chew Toys, 5-Pack", 18.99, 7.10, 10.0, 20),
            ("Grooming Brush", 17.99, 6.80, 6.5, 24),
            ("Pet Water Fountain", 39.99, 20.50, 5.5, 6),
            ("Folding Travel Crate", 74.99, 43.00, 2.0, 2),
            ("Cat Tunnel", 19.99, 8.00, 4.0, 12),
            ("Waste Bags, 300 Count", 13.99, 5.60, 14.0, 30),
            ("Training Treat Pouch", 14.99, 5.10, 5.0, 24),
        ),
    ),
    Category(
        "Outdoor",
        "OUT",
        "Ridgeway Outdoor",
        10,
        2.4,
        MOSTLY_WEEKENDS,
        (
            ("Camping Lantern", 27.99, 12.50, 5.0, 12),
            ("Daypack, 30 L", 59.99, 29.80, 4.5, 6),
            ("Insulated Bottle, 1 L", 32.99, 14.10, 10.5, 16),
            ("Trekking Poles, Pair", 49.99, 25.10, 2.5, 6),
            ("Sleeping Bag, 3-Season", 79.99, 44.00, 2.5, 4),
            ("Folding Camp Chair", 45.99, 24.20, 4.0, 4),
            ("Rechargeable Headlamp", 25.99, 10.80, 6.5, 20),
            ("Dry Bag, 20 L", 21.99, 8.50, 3.5, 16),
            ("Soft Cooler", 54.99, 28.60, 3.5, 4),
            ("Picnic Blanket", 33.99, 14.90, 4.0, 10),
            ("Multi-Tool", 38.99, 18.90, 5.0, 12),
            ("First-Aid Kit", 26.99, 11.80, 6.0, 12),
            ("Parachute Hammock", 31.99, 13.40, 3.5, 10),
        ),
    ),
    Category(
        "Toys",
        "TOY",
        "Brightbox Toys",
        6,
        2.8,
        MOSTLY_WEEKENDS,
        (
            ("Building Blocks, 500 Pieces", 34.99, 16.30, 9.0, 8),
            ("Wooden Train Set", 49.99, 25.00, 4.0, 4),
            ("Puzzle, 1,000 Pieces", 18.99, 7.30, 8.0, 16),
            ("Watercolor Set", 21.99, 8.90, 5.5, 18),
            ("Plush Bear", 24.99, 9.60, 7.0, 12),
            ("Science Experiment Kit", 39.99, 19.20, 5.0, 6),
            ("Pop-Up Play Tent", 44.99, 24.10, 3.0, 4),
            ("Magnetic Tiles, 60 Pieces", 46.99, 23.70, 7.5, 6),
            ("Modeling Clay, 24 Colors", 16.99, 6.50, 7.5, 20),
            ("Family Trivia Game", 26.99, 11.20, 5.0, 10),
            ("Remote-Control Car", 42.99, 22.80, 6.0, 6),
            ("Wooden Abacus", 19.99, 8.40, 2.0, 12),
        ),
    ),
)


def email_for(supplier: str) -> str:
    """A mailbox on the reserved .example domain, so a demo order can never reach a real company."""
    return f"orders@{''.join(ch for ch in supplier.lower() if ch.isalpha())}.example"
