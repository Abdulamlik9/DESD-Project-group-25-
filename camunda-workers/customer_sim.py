"""
Simulates the Customer pool, which is not executable in the diagram.

It publishes the two messages the process waits for:
  order-submitted   starts a new process instance (message start event)
  payment-details   completes the "Receive payment details" receive task

Usage (after `source ./env.sh`):
  python customer_sim.py start                 # new order, two producers
  python customer_sim.py start --out-of-stock  # adds an item with no stock
  python customer_sim.py pay approve           # or: decline | unavailable | invalid
  python customer_sim.py pay approve ORD-1234  # pay a specific order
"""

import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path

from camunda_orchestration_sdk import (
    CamundaAsyncClient,
    MessagePublicationRequest,
    MessagePublicationRequestVariables,
)

LAST_ORDER_FILE = Path(__file__).with_name(".last_order")

BASKET = [
    {"productId": "P-101", "producerId": "PROD-A", "quantity": 2, "unitPrice": 4.00},
    {"productId": "P-205", "producerId": "PROD-B", "quantity": 1, "unitPrice": 4.00},
]
OUT_OF_STOCK_ITEM = {"productId": "P-999", "producerId": "PROD-B", "quantity": 1, "unitPrice": 3.00}

# Simulated payment tokens. A real system never puts card numbers in process variables.
PAYMENTS = {
    "approve": {"cardToken": "tok_approve", "cardLast4": "4242"},
    "decline": {"cardToken": "tok_decline", "cardLast4": "0002"},
    "unavailable": {"cardToken": "tok_unavailable", "cardLast4": "0119"},
    "invalid": {"cardToken": "", "cardLast4": ""},  # sent empty so old values are overwritten
}


async def publish(name: str, correlation_key: str, variables: dict) -> None:
    async with CamundaAsyncClient() as client:
        await client.publish_message(
            data=MessagePublicationRequest(
                name=name,
                correlation_key=correlation_key,
                # Unique per publish: a retry loop needs a fresh payment-details message each time.
                message_id=f"{name}:{correlation_key}:{uuid.uuid4().hex[:8]}",
                time_to_live=300_000,
                variables=MessagePublicationRequestVariables.from_dict(variables),
            )
        )
    print(f"Published {name} for {correlation_key}")


async def start(out_of_stock: bool) -> None:
    order_id = f"ORD-{uuid.uuid4().hex[:6].upper()}"
    basket = BASKET + ([OUT_OF_STOCK_ITEM] if out_of_stock else [])
    await publish("order-submitted", order_id, {
        "orderId": order_id,
        "customerId": "CUST-001",
        "triesLeft": 3,          # required: the "Tries Left?" gateway reads it
        "basketItems": basket,
    })
    LAST_ORDER_FILE.write_text(order_id)
    print(f"Order {order_id} started. Next: python customer_sim.py pay approve")


async def pay(outcome: str, order_id: str | None) -> None:
    order_id = order_id or (LAST_ORDER_FILE.read_text().strip() if LAST_ORDER_FILE.exists() else None)
    if not order_id:
        sys.exit("No order id. Run `python customer_sim.py start` first or pass one.")
    await publish("payment-details", order_id, PAYMENTS[outcome])


def main() -> None:
    if not os.environ.get("CAMUNDA_REST_ADDRESS"):
        sys.exit("SaaS credentials not loaded. Run:  source ./env.sh")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start", help="submit a new order")
    s.add_argument("--out-of-stock", action="store_true", help="include an item with no stock")
    p = sub.add_parser("pay", help="send payment details")
    p.add_argument("outcome", choices=PAYMENTS)
    p.add_argument("order_id", nargs="?")
    args = parser.parse_args()

    if args.command == "start":
        asyncio.run(start(args.out_of_stock))
    else:
        asyncio.run(pay(args.outcome, args.order_id))


if __name__ == "__main__":
    main()
