<div align="center">

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
  <img src="docs/images/banner-light.png" alt="Inventory Planner. An AI agent that checks the stock, investigates, and drafts the order. You approve." width="100%">
</picture></p>

![AI agent](https://img.shields.io/badge/AI_agent-tools_and_memory-FFD43B?style=flat-square) ![Gemini](https://img.shields.io/badge/Gemini-free_tier-4285F4?style=flat-square&logo=googlegemini&logoColor=white) ![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?style=flat-square&logo=fastapi&logoColor=white) ![NumPy](https://img.shields.io/badge/NumPy-forecasting-013243?style=flat-square&logo=numpy&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-storage-003B57?style=flat-square&logo=sqlite&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-no_framework-F7DF1E?style=flat-square&logo=javascript&logoColor=black) ![Docker](https://img.shields.io/badge/Docker-image-2496ED?style=flat-square&logo=docker&logoColor=white) ![Azure](https://img.shields.io/badge/Azure-Container_Apps-0078D4?style=flat-square)

### [🚀 Open the live demo](https://inventory-planner.whitebeach-77a88ac6.centralindia.azurecontainerapps.io)

[What makes it an agent](#-what-makes-it-an-agent) · [How it works](#-how-it-works) · [How good is it?](#-how-good-is-it) · [Run it](#-run-it) · [Azure](#-put-it-on-azure)

</div>

An AI agent that runs purchasing for an online store with 100 products. Every morning it decides for itself what to investigate, tests its ideas, and leaves the owner a short list of orders and price changes to approve. You can argue with it: it looks again and changes its mind.

![A real run: the agent works through the store, the owner says a jump in sales was a one-off, and the agent cuts its order from 890 to 540](docs/images/demo.gif)

<sub>A real run on a free model. Only the waiting time is cut out.</sub>

## 🤖 What makes it an agent

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/agent-dark.png">
  <img src="docs/images/agent-light.png" alt="Every morning the agent asks itself what it needs to know or do next, picks one of its tools, reads the answer, and repeats until it decides it is done. Rules in code check every suggestion, and a refusal makes it rethink. Then you approve, reject, or talk to it, and what you say becomes its memory." width="100%">
</picture></p>

- 🧭 **It chooses its own steps.** Nothing in the code says which product to look at next or when to stop. Two mornings rarely take the same path.
- 🧰 **It uses tools.** Nine of them: scan the store, inspect a product, read its history, test a plan, suggest an order or a price, decide on no change, take a note, finish.
- 🧪 **It tests before it suggests.** "What if demand turns out 30% lower?" is a tool call, not a guess.
- 🚧 **It adapts.** When a rule refuses something, it gets the reason and changes its plan. With $20,000 a day to spend and $27,000 of orders wanted, it has to choose.
- 💬 **It listens.** Tell it "that jump was a one-off" and it investigates again and revises the order.
- 🧠 **It remembers.** Why you rejected something is in its notes the next morning. You can see its notes and delete them.
- 👀 **It shows its work.** Every step is on the dashboard, with what the tool answered.

The store is simulated, so the demo always has something to react to. **Next day** lets shoppers buy, competitors change prices and deliveries arrive.

## 📸 A look inside

| 🤖 Everything the agent did | 🏷️ A price match, with the evidence |
|---|---|
| ![The agent page with its steps, a box to talk to it and its notes](docs/images/agent-page.png) | ![A price cut suggestion showing the competitor's price drop and the sales it cost](docs/images/price-cut.png) |
| 🌙 **Dark mode** | 📱 **On a phone** |
| ![The approvals page in dark mode](docs/images/dark.png) | ![Three phone screens: the list, an order and a price tag](docs/images/phones.png) |

## ⚡ How it works

The loop is about forty lines in `app/agent.py`, without an agent framework:

```
ask the model what to do next
if it wants tools: run them, hand back the answers, ask again
if it does not: it is finished
```

**The tools** (`toolbox.py`) are where the safety is. The model can ask for anything, but the code decides what is allowed:

| The agent wants to... | The code insists on |
|---|---|
| order | staying within the day's buying limit, at least a week and at most 45 days of sales |
| place a big order, or one on a shaky forecast | testing it against weaker demand first |
| lower a price | keeping a 20% margin, earning more than today's price would, and not starting a price war |
| quote a number | a tool having said it. Invented numbers are sent back |
| say a delivery is in time | the delivery really being in time |
| finish | a decision on every product, and a second look when something urgent goes short |

**The forecast** (`forecast.py`) multiplies three things:

> sales on a day = how much it sells on a typical day × how that weekday differs × how much is lost to a cheaper competitor

It learns from 18 weeks of sales, skips days when the product was sold out, and reports how wrong it has been lately. The agent sees that too, and is told to trust it less where it missed.

**If the AI is not available**, built-in rules make the decisions and the dashboard says so. The demo never breaks because a free service is busy.

## 💡 Design choices

- 🧮 **The agent does not do arithmetic.** Tools do, and arithmetic can be tested. The agent decides what to calculate and what to make of it.
- 🔒 **Safety does not depend on the prompt.** The prompt asks nicely, the code makes sure. In testing, a small model tried to suggest a price cut that lost money and to order 6 units just to tick a box. Both became rules.
- 🆓 **Free models are used in turns.** Each has its own daily allowance and is sometimes overloaded, so the agent moves on to the next and remembers who needs a rest.
- 🗣️ **Its words must match what happened.** If it says it changed an order but the tool refused, it is told, and has to correct itself.
- 🔁 **Price matches are temporary.** The regular price returns once nobody is cheaper. Otherwise prices could only ever go down.
- ✋ **It cannot act alone.** There is no tool for ordering or changing a price. Only the owner's click does that.

## 📊 How good is it?

**The arithmetic**, from `evaluate.py`, on ten simulated stores that were not used for tuning:

| Forecast for the next two weeks | |
|---|---|
| Average error | 17.2% |
| Average error of assuming the last two weeks repeat | 20.6% |
| How often the truth lands in the "most likely" range (aim: 80%) | 80.7% |

| 60 days, every suggestion of the built-in rules approved | Sales lost | Sold out | Money in stock |
|---|---|---|---|
| With the planner | 0.5% | 0.6% | $140,446 |
| The simulated previous manager | 1.6% | 1.8% | $186,144 |

**The agent**, from a handful of runs by hand: it stays within the limit, puts urgent products first, and sometimes finds a better fit than the rules, such as ordering one pack less so that everything urgent fits. On the plain sums the rules do about as well. What it adds is judgment in words: finding out why a forecast missed, explaining itself, and changing its mind when you know something it does not. Small free models still write clumsily at times.

The planner and the simulated world were built together, so none of this predicts results for a real shop.

## 🚀 Run it

You need [uv](https://docs.astral.sh/uv/) and a free Gemini key from [Google AI Studio](https://aistudio.google.com/api-keys).

```bash
read -rs K && echo "AGENT_API_KEY=$K" > .env     # paste the key, press Enter
uv run --env-file .env uvicorn app.main:app --port 8000
```

Open http://localhost:8000. A check takes from half a minute to a few minutes, depending on how busy the free models are. Without a key everything works too, with the built-in rules.

```bash
uv run pytest              # tests, with a scripted stand-in for the AI
uv run python evaluate.py  # the numbers above
```

Google may use what is sent to its free tier to improve its products. That is fine for a made-up store, not for a real one.

<details>
<summary>Use another AI service</summary>

Any service that speaks the OpenAI chat format and can call tools works. Set three variables, for example for a model on your own computer through [Ollama](https://ollama.com):

```bash
AGENT_BASE_URL=http://localhost:11434/v1/  AGENT_API_KEY=ollama  AGENT_MODELS=name-of-a-model  AGENT_TIMEOUT=180
```

Start Ollama with `OLLAMA_CONTEXT_LENGTH=16384`. The connection is tested, but the 3-billion-parameter `llama3.2` was too weak for this job, so use a larger model.

</details>

## 🔷 Put it on Azure

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/azure-dark.png">
  <img src="docs/images/azure-light.png" alt="The browser talks to Azure Container Apps, which runs the app. The app saves its database to a storage account after each change and restores it on start. Its image comes from a container registry. A managed identity signs the app in to both. The app asks Google Gemini what to do next." width="100%">
</picture></p>

Sign in with `az login`, start Docker, then:

```bash
./deploy/deploy.sh
```

It creates one resource group, `inventory-planner`, and prints the address of the app. Run it again to update. The key from your `.env` file becomes a secret in Azure.

| What | Why | Cost |
|---|---|---|
| Container Apps (Express) | runs the app, sleeps when nobody uses it | about 5 cents per hour in use, after the monthly free grant that all your Container Apps share |
| Container Registry (Basic) | holds the app's image, privately | about $5 a month |
| Storage account | keeps a copy of the database, so approvals survive a restart | a few cents |
| Managed identity | lets the app sign in to both without passwords | free |
| Google Gemini | the agent's model | free, with a daily allowance |

On an Azure free trial, the app stops when the trial ends (after 30 days, or when the credit is used up) unless you upgrade the subscription.

Remove everything with `az group delete --name inventory-planner`.

## 🛒 Before using it for a real store

- 🔌 **Connect real data.** Replace `simulator.py` with something that fills the same tables from your shop platform and a price-tracking service. Nothing else reads from the simulator.
- 🔐 **Add a login.** Right now anyone with the link can approve, and talk to the agent.
- 💳 **Use a paid AI plan,** so your data stays private and the model is always there.
- 📧 **Send the orders.** Approving marks an order as placed and gives you a form to print or email. It does not contact the supplier.
- 🐘 **Move to a shared database** such as PostgreSQL if more than one copy of the app should run.

## 🔧 Settings

| Variable | Default | |
|---|---|---|
| `AGENT_API_KEY` | none | turns the agent on |
| `AGENT_MODELS` | four free Gemini models | which models to use, in order of preference |
| `AGENT_BASE_URL` | Google Gemini | the AI service |
| `AGENT_TIMEOUT` | `25` | seconds to wait for one answer before trying the next model |
| `AGENT_RUNS_PER_DAY` | `30` | so one visitor cannot use up the free allowance |
| `DAILY_CHECK` | `on` | run one check automatically per day |
| `DATA_DIR` | `data/` | where the database lives |
| `STORAGE_ACCOUNT_URL` | none | Azure Blob Storage for the saved copy, set by the deploy script |

The business rules (buying limit, margin, two weeks of cover and so on) are at the top of `app/config.py`.

---

<sub>Icons from [Lucide](https://lucide.dev), [Simple Icons](https://simpleicons.org) and Microsoft's [Azure architecture icons](https://learn.microsoft.com/azure/architecture/icons/). Lettering in [Barlow Condensed](https://github.com/jpt/barlow).</sub>
