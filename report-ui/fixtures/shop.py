"""An invented shop's help pages, and questions about them."""

from __future__ import annotations

from typing import NamedTuple


class Question(NamedTuple):
    id: str
    ask: str
    page: str
    """The help page that holds the answer."""
    fact: str
    """Words a right answer must contain."""
    answer: str
    tag: str


PAGES: dict[str, str] = {
    "returns-window": "Returns are accepted within 30 days of delivery. Shoes must be unworn and in "
    "their box.",
    "returns-cost": "Returning an item is free from India, Nepal and Sri Lanka. Elsewhere the label "
    "costs 450 rupees.",
    "returns-sale": "Items bought in the final sale cannot be returned, unless they arrive damaged.",
    "refund-time": "Refunds reach the original payment method 5 to 7 working days after we receive "
    "the parcel.",
    "refund-cod": "Cash on delivery orders are refunded to a bank account. Share the IFSC code by email.",
    "refund-partial": "A used item may get a partial refund of up to 50% after inspection.",
    "exchange-size": "One free size exchange is included with every pair of shoes. The new size is "
    "held for 48 hours.",
    "exchange-color": "Colour changes count as a new order. Return the first item for a refund.",
    "ship-standard": "Standard shipping takes 3 to 5 working days and is free above 999 rupees.",
    "ship-express": "Express shipping arrives the next working day if ordered before 2 pm. It costs "
    "199 rupees.",
    "ship-remote": "Leh, Andaman and the North East need 9 working days. Express is not available there.",
    "ship-abroad": "We ship to 14 countries. Customs duty is paid by the customer on delivery.",
    "ship-split": "Large orders may arrive in several parcels. Each has its own tracking number.",
    "track-late": "If tracking has not moved for 72 hours, contact us and we open a case with the courier.",
    "order-cancel": "Orders can be cancelled until they are packed, usually within 2 hours of payment.",
    "order-change": "The delivery address can be changed once, before the parcel leaves our "
    "warehouse in Pune.",
    "pay-emi": "EMI is offered on orders above 3,000 rupees with cards from 9 banks.",
    "pay-failed": "If money left your account but no order appeared, it is returned automatically "
    "in 3 working days.",
    "pay-giftcard": "Gift cards are valid for 12 months and can be combined with one other payment method.",
    "care-leather": "Clean leather with a dry cloth. Use neutral cream once a month and never "
    "machine wash it.",
    "care-canvas": "Canvas shoes can be hand washed in cold water. Dry them away from direct sunlight.",
    "warranty-sole": "Soles are covered for 6 months against splitting. Normal wear is not covered.",
    "member-points": "Members earn 1 point for every 10 rupees. Points expire after 18 months.",
    "store-hours": "The Pune store is open from 11 am to 8 pm and closed on Tuesdays.",
}

QUESTIONS: tuple[Question, ...] = (
    Question(
        "refund-window",
        "How long do I have to return shoes I just got?",
        "returns-window",
        "30 days",
        "You can return them within 30 days of delivery, as long as they are unworn and in their box.",
        "returns",
    ),
    Question(
        "return-cost-nepal",
        "I live in Kathmandu. Do I pay to send something back?",
        "returns-cost",
        "free",
        "No, returning an item from Nepal is free.",
        "returns",
    ),
    Question(
        "final-sale",
        "Can I return a jacket from the final sale if I don't like it?",
        "returns-sale",
        "cannot be returned",
        "Final sale items cannot be returned unless they arrive damaged.",
        "returns",
    ),
    Question(
        "refund-time",
        "When will I see the money after you get my parcel?",
        "refund-time",
        "5 to 7 working days",
        "The refund reaches your original payment method 5 to 7 working days after we receive it.",
        "refunds",
    ),
    Question(
        "refund-cod",
        "I paid cash at the door. How do I get refunded?",
        "refund-cod",
        "bank account",
        "We refund cash orders to a bank account. Please email us the IFSC code.",
        "refunds",
    ),
    Question(
        "refund-used",
        "I wore the boots twice. Will I still get something back?",
        "refund-partial",
        "50%",
        "Possibly: a used item can get a partial refund of up to 50% after we inspect it.",
        "refunds",
    ),
    Question(
        "size-exchange",
        "These are too small. Does swapping the size cost anything?",
        "exchange-size",
        "free",
        "No. Every pair includes one free size exchange, and we hold the new size for 48 hours.",
        "exchanges",
    ),
    Question(
        "colour-swap",
        "Can I swap blue for black?",
        "exchange-color",
        "new order",
        "A colour change counts as a new order. Return the blue pair for a refund first.",
        "exchanges",
    ),
    Question(
        "shipping-free",
        "From what amount is delivery free?",
        "ship-standard",
        "999",
        "Standard shipping is free above 999 rupees and takes 3 to 5 working days.",
        "shipping",
    ),
    Question(
        "express-cutoff",
        "If I order at 1 pm, does express arrive tomorrow?",
        "ship-express",
        "2 pm",
        "Yes, orders placed before 2 pm arrive the next working day. Express costs 199 rupees.",
        "shipping",
    ),
    Question(
        "ship-leh",
        "How many days to Leh?",
        "ship-remote",
        "9 working days",
        "Leh takes 9 working days, and express is not available there.",
        "shipping",
    ),
    Question(
        "customs-duty",
        "Who pays customs if I order from Dubai?",
        "ship-abroad",
        "customer",
        "The customer pays customs duty on delivery.",
        "shipping",
    ),
    Question(
        "two-parcels",
        "Only half my order came. Is the rest lost?",
        "ship-split",
        "tracking number",
        "Probably not. Large orders can arrive in several parcels, each with its own tracking number.",
        "shipping",
    ),
    Question(
        "stuck-parcel",
        "Tracking has said the same thing since Monday. What now?",
        "track-late",
        "72 hours",
        "If it has not moved for 72 hours, contact us and we open a case with the courier.",
        "shipping",
    ),
    Question(
        "cancel-order",
        "Can I still cancel? I paid ten minutes ago.",
        "order-cancel",
        "2 hours",
        "Yes, orders can be cancelled until they are packed, usually within 2 hours of payment.",
        "orders",
    ),
    Question(
        "change-address",
        "I typed the wrong flat number. Can you fix it?",
        "order-change",
        "before",
        "Yes, the address can be changed once, before the parcel leaves our warehouse.",
        "orders",
    ),
    Question(
        "emi-minimum",
        "What is the minimum for EMI?",
        "pay-emi",
        "3,000",
        "EMI is offered on orders above 3,000 rupees.",
        "payments",
    ),
    Question(
        "double-charge",
        "Money is gone but I have no order!",
        "pay-failed",
        "3 working days",
        "It is returned automatically within 3 working days if no order was created.",
        "payments",
    ),
    Question(
        "gift-card-expiry",
        "Does a gift card expire?",
        "pay-giftcard",
        "12 months",
        "Yes, gift cards are valid for 12 months.",
        "payments",
    ),
    Question(
        "leather-wash",
        "Can leather boots go in the washing machine?",
        "care-leather",
        "never machine wash",
        "No, never machine wash leather. Use a dry cloth and neutral cream once a month.",
        "products",
    ),
    Question(
        "canvas-wash",
        "How should I wash canvas shoes?",
        "care-canvas",
        "cold water",
        "Hand wash them in cold water and dry them away from direct sunlight.",
        "products",
    ),
    Question(
        "split-sole",
        "The sole split after four months. Am I covered?",
        "warranty-sole",
        "6 months",
        "Yes, soles are covered against splitting for 6 months.",
        "products",
    ),
    Question(
        "points-expiry",
        "Do my points run out?",
        "member-points",
        "18 months",
        "Points expire 18 months after you earn them.",
        "orders",
    ),
    Question(
        "open-tuesday",
        "Is the Pune shop open on Tuesday?",
        "store-hours",
        "closed on Tuesdays",
        "No, the Pune store is closed on Tuesdays. Other days it opens from 11 am to 8 pm.",
        "products",
    ),
)

MUST_PASS = {"refund-window", "double-charge"}

WRONG_ANSWERS = (
    "I'm sorry, the help pages I was given do not mention this. Please contact our support team.",
    "I could not find that in our help pages. Our team can confirm it for you by email.",
)
