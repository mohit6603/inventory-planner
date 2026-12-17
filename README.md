# Inventory Planner

**Live demo:** https://inventory-planner.whitebeach-77a88ac6.centralindia.azurecontainerapps.io

An automated store manager. It watches stock and competitor prices, forecasts demand, and drafts purchase orders for a person to approve before the store runs out.

Every day, or when you press **Run check**, it:

1. **Looks** at stock, sales and three competitors' prices for 100 products.
2. **Forecasts** what each product will sell over the next two weeks.
3. **Decides** for each product: do nothing, lower the price, or order more, and says why.
4. **Drafts** the purchase order or price change and puts it in the approval list.
5. **Waits.** Nothing is ordered and no price moves until a person clicks Approve.

The store is simulated, so the demo always has something to react to: **Next day** lets shoppers buy, competitors change prices and deliveries arrive.

## Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. It works without any account or key: built-in rules make the decisions.

**To have Claude decide and write the explanations**, sign in with `ant auth login` ([Anthropic's CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)) or set `ANTHROPIC_API_KEY`, then start the app again. The dashboard always says who made each decision.

```bash
uv run pytest              # tests
uv run python evaluate.py  # how good the forecast and the decisions are
```

## How it works

```
 simulator.py ──► sales, stock, prices ──► planner.py ──► claude.py or rules.py ──► approval list ──► approvals.py
 (the outside      (SQLite tables)          forecasts,     picks one option,         (dashboard)       places the order,
  world)                                    works out      explains it                                 changes the price
                                            the options
```

**The forecast** (`forecast.py`) multiplies three things:

> sales on a day = how much it sells on a typical day × how that weekday differs × how much is lost to a cheaper competitor

It walks through 18 weeks of sales, predicts each day before looking at it, and adjusts by how wrong it was.

**When to order:** when stock, plus what is already on the way, falls to the sales expected before a new delivery could arrive, plus a safety margin for busier days (`1.65 × the typical error`, meant to cover about 95% of cases).

**How much:** enough to last until two weeks after the delivery, rounded up to full packs.

**When to match a price:** only if it should earn more over two weeks than holding, and never below a 20% margin. The estimate comes from the store's own history: how far sales fell in past undercuts.

**The AI's part:** the code works out the options and Claude picks one and explains it. The answer format has no field for a quantity or a price, so it cannot invent one. Only products that need attention are sent, usually 8 to 15 of the 100.

## Design choices

- **Why not let the AI do the arithmetic?** A wrong number here costs real money, and arithmetic can be tested. Judging a trade-off and explaining it in plain words is what the model is good at.
- **What if the AI is down, refuses, or picks something that was not offered?** The rules take over, for that product or for the whole check, and the dashboard says so.
- **Sold-out days are ignored.** Zero sales with an empty shelf does not mean nobody wanted it. Learning from those days would make the store under-order exactly its most popular products.
- **The forecast knows about competitor prices.** Without that, a competitor's sale looks like the product going out of fashion.
- **Running low beats being undercut.** Cutting the price of something about to sell out only empties the shelf sooner.
- **Price matches are temporary.** The regular price returns once nobody is cheaper. Otherwise prices could only ever go down.
- **It admits doubt.** Every product shows what the forecast would have said two weeks ago next to what really sold, with a warning when the two are far apart.

## How good is it?

From `evaluate.py`, on ten simulated stores that were not used for tuning:

| Forecast for the next two weeks | |
|---|---|
| Average error | 17.2% |
| Average error of assuming the last two weeks repeat | 20.6% |
| How often the truth lands in the "most likely" range (aim: 80%) | 80.7% |

| 60 days, every suggestion approved | Sales lost | Sold out | Money in stock |
|---|---|---|---|
| With the planner | 0.5% | 0.6% | $140,670 |
| The simulated previous manager | 1.6% | 1.8% | $186,144 |

The planner and the simulated world were built together, so this shows the method works as designed. It does not predict results for a real shop.

## Put it on Azure

Sign in with `az login`, start Docker, then:

```bash
./deploy/deploy.sh
```

It creates one resource group, `inventory-planner`, and prints the address of the app. Run it again to update. To use Claude there, give it a key once; it is kept as a secret in Azure and reused on later runs:

```bash
read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY   # paste the key, press Enter; it stays out of your history
./deploy/deploy.sh
```

| What | Why | Cost |
|---|---|---|
| Container Apps (Express) | runs the app, sleeps when nobody uses it | about 5 cents per hour in use, after the monthly free grant that all your Container Apps share |
| Container Registry (Basic) | holds the app's image, privately | about $5 a month |
| Storage account | keeps a copy of the database, so approvals survive a restart | a few cents |
| Managed identity | lets the app sign in to both without passwords | free |

On an Azure free trial, the app stops when the trial ends (after 30 days, or when the credit is used up) unless you upgrade the subscription.

Remove everything with `az group delete --name inventory-planner`.

Claude is billed separately by Anthropic. One check sends about 4,000 tokens and gets a few thousand back, so expect around 10 cents with Claude Opus 5.5 (an estimate, check your first bill). The app stops at 20 Claude checks a day (`CLAUDE_CHECKS_PER_DAY`) because anyone with the link can press the button.

## Before using it for a real store

- **Connect real data.** Replace `simulator.py` with something that fills the same tables from your shop platform and a price-tracking service. Nothing else reads from the simulator.
- **Add a login.** Right now anyone with the link can approve.
- **Send the orders.** Approving marks an order as placed and gives you a form to print or email. It does not contact the supplier.
- **Move to a shared database** such as PostgreSQL if more than one copy of the app should run.

## Settings

| Variable | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | turns Claude on |
| `PLANNER_MODEL` | `claude-opus-5-5` | which Claude model decides |
| `PLANNER_EFFORT` | `medium` | how long it thinks: `low`, `medium`, `high` |
| `CLAUDE_CHECKS_PER_DAY` | `20` | spending guard |
| `DAILY_CHECK` | `on` | run one check automatically per day |
| `DATA_DIR` | `data/` | where the database lives |
| `STORAGE_ACCOUNT_URL` | none | Azure Blob Storage for the saved copy, set by the deploy script |

The business rules (two weeks of cover, 20% margin, 5% price gap and so on) are at the top of `app/config.py`.
