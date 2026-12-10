"""
Job workers for the "Payment Processing and Stock management" process (Use Case 2).

Every BPMN element that has a job type in the diagram needs a worker here,
otherwise its job waits forever. The job types below are copied exactly from
the diagram. If you rename one in Web Modeler, change it in JOB_TYPES too.

The payment service and the stock database are simulated in memory.
No real card data is used: the customer sends a payment token, never a card number.
"""

from decimal import Decimal, ROUND_HALF_UP

from camunda_orchestration_sdk import (
    CamundaAsyncClient,
    ConnectedJobContext,
    JobError,
    WorkerConfig,
)

# --- Job types, exactly as they appear in the BPMN -------------------------
JOB_TYPES = {
    "notify_user": "notify_user",                    # Send task: Notify to enter details
    "validate": "validate",                          # Service task: Validate Request
    "validate_error": "validate_error",              # Service task: Validation error returned
    "authorise": "authorise_transfer",               # Service task: Authorise the Funds transfer
    "authorise_error": "authorise_error",            # Service task: Authorisation Error
    "payment_confirmed": "notify_producers",        # Service task: Payment confirmed
    "payment_successful": "notify_marketplace_successful",      # Message end: Payment Successful
    "deduct_stock": "deduct_stock",                  # Service task: Deduct Stock
    "refund": "Refunding",                           # Service task: Refund Payment
    "order_confirmed": "payment-confirmed",          # Message end: Order Confirmed
    "payment_cancelled": "payment-cancelled",        # Message end: Cancelled
    "payment_failed": "payment-failed",              # Message end: Payment Failed
    "calculate_commission": "calculate_commission",  # Optional service task (see README)
}

# BPMN error code for the "payment service unavailable" error boundary.
SERVICE_UNAVAILABLE = "PAYMENT_SERVICE_UNAVAILABLE"

# --- Simulated data ---------------------------------------------------------
# In-memory stock. Resets when the workers restart. Task 2 can swap this for a database.
STOCK: dict[str, int] = {"P-101": 50, "P-205": 50, "P-999": 0}

COMMISSION_RATE = Decimal("0.05")

# Payment tokens the simulated payment service understands.
APPROVE, DECLINE, UNAVAILABLE = "tok_approve", "tok_decline", "tok_unavailable"

# Orders that have already hit a simulated outage, so the retry succeeds.
_outage_seen: set[str] = set()


# --- Pure business logic (no Camunda calls, easy to test) -------------------
def money(value) -> Decimal:
    """Round to pence."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def order_total(items: list[dict]) -> Decimal:
    return money(sum((Decimal(str(i["unitPrice"])) * int(i["quantity"]) for i in items), Decimal("0")))


def producer_split(items: list[dict]) -> tuple[list[dict], Decimal]:
    """Amount owed to each producer after the marketplace's 5% commission."""
    subtotals: dict[str, Decimal] = {}
    for item in items:
        line = Decimal(str(item["unitPrice"])) * int(item["quantity"])
        subtotals[item["producerId"]] = subtotals.get(item["producerId"], Decimal("0")) + line

    producer_orders, total_commission = [], Decimal("0")
    for producer_id, subtotal in subtotals.items():
        subtotal = money(subtotal)
        commission = money(subtotal * COMMISSION_RATE)
        total_commission += commission
        producer_orders.append({
            "producerId": producer_id,
            "subtotal": float(subtotal),
            "commission": float(commission),
            "producerPayout": float(subtotal - commission),
        })
    return producer_orders, total_commission


def validation_errors(v: dict) -> list[str]:
    errors = []
    items = v.get("basketItems") or []
    if not v.get("orderId"):
        errors.append("orderId missing")
    if not items:
        errors.append("basket is empty")
    if any(int(i.get("quantity", 0)) <= 0 for i in items):
        errors.append("quantity must be at least 1")
    token = v.get("cardToken") or ""
    if not token.startswith("tok_"):
        errors.append("payment token missing or invalid")
    last4 = str(v.get("cardLast4") or "")
    if not (len(last4) == 4 and last4.isdigit()):
        errors.append("card last 4 digits invalid")
    return errors


# --- Workers -----------------------------------------------------------------
async def notify_user(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    job.log.info(
        f"[notify] Ask customer {v.get('customerId')} to enter payment details "
        f"for {v.get('orderId')} ({v.get('triesLeft')} tries left)"
    )
    return {"customerNotified": True}


async def validate(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    errors = validation_errors(v)
    total = order_total(v.get("basketItems") or []) if not errors else Decimal("0")
    job.log.info(f"[validate] {v.get('orderId')}: {'valid' if not errors else errors}")
    return {"isValid": not errors, "validationErrors": errors, "orderTotal": float(total)}


async def validate_error(job: ConnectedJobContext) -> dict[str, object]:
    # The BPMN output mapping decrements triesLeft; nothing else to return.
    v = job.variables.to_dict()
    job.log.info(f"[validate_error] {v.get('orderId')}: {v.get('validationErrors')}")
    return {}


async def authorise_transfer(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    order_id, token = v["orderId"], v.get("cardToken")

    if token == UNAVAILABLE and order_id not in _outage_seen:
        # First attempt hits a simulated outage; the retry after the timer succeeds.
        _outage_seen.add(order_id)
        job.log.info(f"[authorise] {order_id}: payment service unavailable")
        raise JobError(error_code=SERVICE_UNAVAILABLE, message="Simulated payment service outage")

    if token == DECLINE:
        job.log.info(f"[authorise] {order_id}: declined")
        return {"fundsCaptured": False, "paymentStatus": "DECLINED"}

    job.log.info(f"[authorise] {order_id}: £{v.get('orderTotal')} captured")
    return {"fundsCaptured": True, "paymentStatus": "CAPTURED", "paymentReference": f"PAY-{order_id}"}


async def authorise_error(job: ConnectedJobContext) -> dict[str, object]:
    # The BPMN output mapping decrements triesLeft.
    v = job.variables.to_dict()
    job.log.info(f"[authorise_error] {v.get('orderId')}: {v.get('paymentStatus')}")
    return {}


async def calculate_commission(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    producer_orders, commission = producer_split(v["basketItems"])
    job.log.info(f"[commission] {v.get('orderId')}: marketplace £{commission}, {producer_orders}")
    return {"producerOrders": producer_orders, "marketplaceCommission": float(commission)}


async def payment_confirmed(job: ConnectedJobContext) -> dict[str, object]:
    result = await calculate_commission(job)
    result["paid"] = True
    return result


async def payment_successful(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    job.log.info(f"[to Marketplace] Payment successful for {v.get('orderId')} ({v.get('paymentReference')})")
    return {"marketplaceNotified": True}


async def deduct_stock(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    items = v.get("basketItems") or []
    shortfall = [
        i["productId"] for i in items if STOCK.get(i["productId"], 0) < int(i["quantity"])
    ]
    if shortfall:
        # All or nothing: deduct nothing if any line can't be filled.
        job.log.info(f"[stock] {v.get('orderId')}: insufficient stock for {shortfall}")
        return {"stockUpdated": False, "stockShortfall": shortfall}

    for i in items:
        STOCK[i["productId"]] -= int(i["quantity"])
    job.log.info(f"[stock] {v.get('orderId')}: deducted. Stock now {STOCK}")
    return {"stockUpdated": True, "stockShortfall": []}


async def refund(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    job.log.info(f"[refund] {v.get('orderId')}: refunding £{v.get('orderTotal')} ({v.get('paymentReference')})")
    return {"refunded": True, "refundAmount": v.get("orderTotal")}


async def order_confirmed(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    for p in v.get("producerOrders") or []:
        job.log.info(f"[to Producer {p['producerId']}] Order {v.get('orderId')}: payout £{p['producerPayout']}")
    return {"producersNotified": True}


async def payment_cancelled(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    job.log.info(f"[to Customer] Order {v.get('orderId')} cancelled and refunded: {v.get('stockShortfall')}")
    return {"customerNotifiedOfCancellation": True}


async def payment_failed(job: ConnectedJobContext) -> dict[str, object]:
    v = job.variables.to_dict()
    job.log.info(f"[to Marketplace] Payment failed for {v.get('orderId')}: no tries left")
    return {"marketplaceNotified": True}


HANDLERS = {
    "notify_user": notify_user,
    "validate": validate,
    "validate_error": validate_error,
    "authorise": authorise_transfer,
    "authorise_error": authorise_error,
    "payment_confirmed": payment_confirmed,
    "payment_successful": payment_successful,
    "deduct_stock": deduct_stock,
    "refund": refund,
    "order_confirmed": order_confirmed,
    "payment_cancelled": payment_cancelled,
    "payment_failed": payment_failed,
    "calculate_commission": calculate_commission,
}


def register_workers(client: CamundaAsyncClient) -> None:
    """Register one worker per job type."""
    for key, handler in HANDLERS.items():
        job_type = JOB_TYPES[key]
        client.create_job_worker(
            config=WorkerConfig(
                job_type=job_type,
                job_timeout_milliseconds=30_000,
                max_concurrent_jobs=5,
                worker_name=f"uc2-{job_type.lower().replace(' ', '-')}",
            ),
            callback=handler,
            execution_strategy="async",
        )
