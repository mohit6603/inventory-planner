<div align="center">

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
  <img src="docs/images/banner-light.png" alt="Inventory Planner. Watches stock and rival prices, forecasts demand, and drafts the order. You approve." width="100%">
</picture></p>

![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white) ![NumPy](https://img.shields.io/badge/NumPy-forecasting-013243?style=flat-square&logo=numpy&logoColor=white) ![Claude](https://img.shields.io/badge/Claude-decisions-D97757?style=flat-square&logo=claude&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-storage-003B57?style=flat-square&logo=sqlite&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-no_framework-F7DF1E?style=flat-square&logo=javascript&logoColor=black) ![Docker](https://img.shields.io/badge/Docker-image-2496ED?style=flat-square&logo=docker&logoColor=white) ![Azure](https://img.shields.io/badge/Azure-Container_Apps-0078D4?style=flat-square)

### [🚀 Open the live demo](https://inventory-planner.whitebeach-77a88ac6.centralindia.azurecontainerapps.io)

[What it does](#-what-it-does) · [How it works](#-how-it-works) · [How good is it?](#-how-good-is-it) · [Run it](#-run-it) · [Azure](#-put-it-on-azure)

</div>

An automated store manager. It watches stock and competitor prices, uses forecasting math to predict demand, and drafts purchase orders for a person to approve before the store runs out.

![Approving an order and a price cut, then moving the store to the next day](docs/images/demo.gif)

## ✨ What it does

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.png">
  <img src="docs/images/how-it-works-light.png" alt="Five steps that repeat every day: check stock, sales and rival prices for 100 products; forecast two weeks of sales; decide whether to do nothing, lower the price or order more; draft the purchase order or price tag; and wait for you to approve." width="100%">
</picture></p>

The store is simulated, so the demo always has something to react to. **Next day** lets shoppers buy, competitors change prices and deliveries arrive.

## 📸 A look inside

| 🏷️ A price match, with the evidence | 📦 All 100 products at a glance |
|---|---|
| ![A price cut suggestion showing the competitor's price drop and the sales it cost](docs/images/price-cut.png) | ![A table of every product with stock, forecast, prices and status](docs/images/products.png) |
| 🌙 **Dark mode** | 📱 **On a phone** |
| ![The approvals page in dark mode](docs/images/dark.png) | ![Three phone screens: the list, an order and a price tag](docs/images/phones.png) |

## 🧠 How it works

```mermaid
flowchart LR
    S["🏪 <b>simulator.py</b><br>the outside world"] --> D[("🗄️ SQLite<br>sales, stock, prices")]
    D --> P["📐 <b>forecast.py</b>, <b>planner.py</b><br>work out the options"]
    P --> C{"🧠 <b>claude.py</b> or <b>rules.py</b><br>picks one, says why"}
    C --> L["📋 Approval list"]
    L -- "you click Approve" --> A["✅ <b>approvals.py</b><br>places the order,<br>changes the price"]
    A --> D
```

**The forecast** (`forecast.py`) multiplies three things:

> sales on a day = how much it sells on a typical day × how that weekday differs × how much is lost to a cheaper competitor

It walks through 18 weeks of sales, predicts each day before looking at it, and adjusts by how wrong it was.

**When to order:** when stock, plus what is already on the way, falls to the sales expected before a new delivery could arrive, plus a safety margin for busier days (`1.65 × the typical error`, meant to cover about 95% of cases).

**How much:** enough to last until two weeks after the delivery, rounded up to full packs.

**When to match a price:** only if it should earn more over two weeks than holding, and never below a 20% margin. The estimate comes from the store's own history: how far sales fell in past undercuts.

**The AI's part:** the code works out the options and Claude picks one and explains it. The answer format has no field for a quantity or a price, so it cannot invent one. Only products that need attention are sent, usually 8 to 15 of the 100.

## 💡 Design choices

- 🧮 **Why not let the AI do the arithmetic?** A wrong number here costs real money, and arithmetic can be tested. Judging a trade-off and explaining it in plain words is what the model is good at.
- 🛟 **What if the AI is down, refuses, or picks something that was not offered?** The rules take over, for that product or for the whole check, and the dashboard says so.
- 🚫 **Sold-out days are ignored.** Zero sales with an empty shelf does not mean nobody wanted it. Learning from those days would make the store under-order exactly its most popular products.
- 👀 **The forecast knows about competitor prices.** Without that, a competitor's sale looks like the product going out of fashion.
- ⏳ **Running low beats being undercut.** Cutting the price of something about to sell out only empties the shelf sooner.
- 🔁 **Price matches are temporary.** The regular price returns once nobody is cheaper. Otherwise prices could only ever go down.
- 🤔 **It admits doubt.** Every product shows what the forecast would have said two weeks ago next to what really sold, with a warning when the two are far apart.

## 📊 How good is it?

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

## 🚀 Run it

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

## 🔷 Put it on Azure

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/azure-dark.png">
  <img src="docs/images/azure-light.png" alt="The browser talks to Azure Container Apps, which runs the app. The app saves its database to a storage account after each change and restores it on start. Its image comes from a container registry. A managed identity signs the app in to both. The app can call the Claude API to decide and explain." width="100%">
</picture></p>

Sign in with `az login`, start Docker, then:

```bash
./deploy/deploy.sh
```

It creates one resource group, `inventory-planner`, and prints the address of the app. Run it again to update. To use Claude there, give it a key once; it is kept as a secret in Azure and reused on later runs:

```bash
read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY  # paste the key, press Enter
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

## 🛒 Before using it for a real store

- 🔌 **Connect real data.** Replace `simulator.py` with something that fills the same tables from your shop platform and a price-tracking service. Nothing else reads from the simulator.
- 🔐 **Add a login.** Right now anyone with the link can approve.
- 📧 **Send the orders.** Approving marks an order as placed and gives you a form to print or email. It does not contact the supplier.
- 🐘 **Move to a shared database** such as PostgreSQL if more than one copy of the app should run.

## 🔧 Settings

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

---

<sub>Icons from [Lucide](https://lucide.dev), [Simple Icons](https://simpleicons.org) and Microsoft's [Azure architecture icons](https://learn.microsoft.com/azure/architecture/icons/). Lettering in [Barlow Condensed](https://github.com/jpt/barlow).</sub>
