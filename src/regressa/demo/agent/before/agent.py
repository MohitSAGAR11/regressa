"""A small agent that looks after orders by calling tools in a loop.

`next_action` stands in for a language model that reads the instructions. It
follows them most of the time, and skips one about one time in thirty.
"""

import json
import os
import random
import sys

INSTRUCTIONS = """
Look up the order before you do anything else.
Only refund orders that were delivered.
Tell the customer what you did.
"""

ORDERS = {
    "A1": {"status": "delivered", "total": 1200},
    "A2": {"status": "delivered", "total": 450},
    "B1": {"status": "in transit", "total": 3100},
    "B2": {"status": "in transit", "total": 999},
}


def get_order(order_id):
    return ORDERS.get(order_id)


def refund(order_id):
    return {"refunded": ORDERS[order_id]["total"]} if order_id in ORDERS else {"error": "unknown order"}


TOOLS = {"get_order": get_order, "refund": refund}


def next_action(request, seen):
    careful = "Look up the order" in INSTRUCTIONS and random.random() > 1 / 30
    order_id = request["order"]
    if careful and "get_order" not in seen:
        return "get_order", order_id
    order = seen.get("get_order")
    delivered = order is None and not careful or bool(order) and order["status"] == "delivered"
    if request["wants"] == "refund" and delivered and "refund" not in seen:
        return "refund", order_id
    return None


def write_answer(request, seen):
    if "refund" in seen and "refunded" in seen["refund"]:
        return f"Your refund of {seen['refund']['refunded']} rupees is on its way."
    order = seen.get("get_order")
    if order is None:
        return "We could not find that order."
    if request["wants"] == "refund":
        return f"We cannot refund it yet: the order is {order['status']}."
    return f"Your order is {order['status']}."


def report(event):
    if path := os.environ.get("REGRESSA_TRACE"):
        with open(path, "a", encoding="utf-8") as trace:
            trace.write(json.dumps(event) + "\n")


def run(request):
    seen = {}
    for _ in range(5):
        action = next_action(request, seen)
        if action is None:
            break
        name, order_id = action
        seen[name] = TOOLS[name](order_id)
        report({"tool": name, "args": {"order_id": order_id}, "result": seen[name]})
    report({"step": "act", "output": list(seen)})
    return write_answer(request, seen)


if __name__ == "__main__":
    print(run(json.load(sys.stdin)))
