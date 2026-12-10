# Camunda workers: Payment Processing and Stock Management (Use Case 2)

Python job workers for the executable `Payment System & Stock Management` BPMN, running on our Camunda 8 SaaS cluster. The payment service and stock database are simulated.

## Folder layout

```
DESD-Project-group-25-/
  bpmn/
    Payment System & Stock Management.bpmn   (export from Web Modeler after each change)
  camunda-workers/
    .gitignore           keeps credentials and .venv out of git
    README.md
    requirements.txt
    env.sh               loads SaaS credentials into the terminal
    main.py              starts the workers
    workers.py           one handler per BPMN job type
    customer_sim.py      plays the Customer pool: starts orders, sends payment details
    credentials-env.sh   YOUR OWN copy, never committed
```

## Job types the diagram must contain

These must match the BPMN exactly (case, spaces, hyphens vs underscores). If you rename one in Web Modeler, change `JOB_TYPES` in `workers.py`.

| BPMN element | Type | Job type |
| --- | --- | --- |
| Notify to enter details | Send task | `notify_user` |
| Validate Request | Service task | `validate` |
| Validation error returned | Service task | `validate_error` |
| Authorise the Funds transfer | Service task | `authorise_transfer` |
| Authorisation Error | Service task | `authorise_error` |
| Payment confirmed | Service task | `payment_confirmed` |
| Payment Successful | Message end event | `payment_successful` |
| Deduct Stock | Service task | `Deduct Stock accordingly` |
| Refund Payment | Service task | `Refunding` |
| Order Confirmed | Message end event | `payment-confirmed` |
| Cancelled | Message end event | `payment-cancelled` |
| Payment Failed | Message end event | `payment-failed` |

Messages: start event `order-submitted`; receive task `payment-details` with correlation key `=orderId`.

## Diagram change needed for the outage path

The case study says a payment-service outage must retry, not terminate. Add this to the diagram:

1. Attach an **Error Boundary Event** to *Authorise the Funds transfer*. Error code: `PAYMENT_SERVICE_UNAVAILABLE`.
2. Connect it to an **Intermediate Timer Event**, duration `PT30S`.
3. Connect the timer to an exclusive merge gateway placed just before *Authorise the Funds transfer*, so the task runs again.

Without this, test 5 below raises an incident instead of retrying.

## One-time setup (macOS)

1. In Camunda Console: cluster > **API** > **Create new client** with the Orchestration Cluster API scope. Download the credentials file and save it in this folder as `credentials-env.sh`. The secret is shown once.
2. In a terminal in this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

3. In Web Modeler, deploy the diagram from the group project to the cluster.

## Running

Terminal 1, the workers:

```bash
source .venv/bin/activate
source ./env.sh
python main.py
```

Terminal 2, the customer:

```bash
source .venv/bin/activate
source ./env.sh
python customer_sim.py start
python customer_sim.py pay approve
```

Watch Terminal 1 for each step and Operate for the token path and variables.

## Tests

Start a new order for each test. Run `pay` again each time the worker logs `[notify]`.

| # | Commands | Expected path | Check in Operate |
| --- | --- | --- | --- |
| 1 | `start`, `pay approve` | Payment Successful and Order Confirmed | `orderTotal` 12.0, `marketplaceCommission` 0.6, payouts 7.6 and 3.8 |
| 2 | `start`, `pay invalid`, `pay approve` | Validation error, loop, then confirmed | `triesLeft` 2 |
| 3 | `start`, `pay decline`, `pay approve` | Authorisation error, loop, then confirmed | `triesLeft` 2 |
| 4 | `start`, then three failing `pay` (`decline` or `invalid`) | Payment Failed | `triesLeft` 0 |
| 5 | `start`, `pay unavailable` | Error boundary, 30 s wait, retry succeeds | boundary path taken, no incident |
| 6 | `start --out-of-stock`, `pay approve` | Stock Updated? No, Refund, Cancelled | `stockShortfall` ["P-999"], `refunded` true |

Stock is held in memory and resets when `main.py` restarts.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| A task waits forever | Job type in Operate differs from `JOB_TYPES`, or workers aren't running |
| `SaaS credentials not loaded` | Run `source ./env.sh` in that terminal |
| Receive task never completes | Run `customer_sim.py pay ...` for the same `orderId` |
| Incident on *Tries Left?* | `triesLeft` missing: start orders with `customer_sim.py start` |
| Incident on Authorise with `PAYMENT_SERVICE_UNAVAILABLE` | Error boundary not added, or its error code differs |
| 401 / 403 | Wrong or under-scoped API client; create a new one |

## Data protection note

Only a payment token and the last four card digits enter the process. Process variables are visible in Operate, so card numbers must never be stored there (PCI DSS, UK GDPR).

## AI use

Worker code drafted with assistance from Claude (Anthropic) and reviewed, tested and adapted by Abokor The BPMN models were produced by the group.
