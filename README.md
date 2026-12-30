# OptiCrust

From oven to doorstep. Plans one night for a wholesale bakery: which stops the van makes, when it leaves, and what goes into each oven and when, so that everything is baked, cooled and packed just in time.

Built with Python, Streamlit and Google OR-Tools.

> Demo data. The shops are real Chicago businesses at public addresses, but every order, delivery window, access type and schedule is invented.

## Run it

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Run the tests with `pip install pytest` and then `pytest`.

## How it works

The problem is solved in two stages, with feedback between them.

1. **Routes** (`bakery/routing.py`). A multi-trip vehicle routing problem with time windows for one van. It serves as many customers as possible, then minimizes driving.
2. **Baking** (`bakery/baking.py`). Trips and stop order are now fixed. A quick simulated schedule (`bakery/starter.py`) gives the solver its starting point. The model then picks exact departures, oven loads and packing times. It uses the fewest packers that respect the freshness limits, then keeps the time from oven to van short.
3. **Feedback** (`bakery/planner.py`). If baking cannot meet the windows, Stage 2 returns the earliest departures it can support, and Stage 1 plans again with those limits.

`bakery/verify.py` then replays the finished plan against the bakery rules. It shares no code with the solvers.

### Rules in the model

| Area | Rule |
|---|---|
| Croissant ovens | 2 ovens, 180 pieces each. 2 minutes to load, 30 to bake, 2 to unload. Flavors can share an oven |
| Bread oven | 4 decks, each 100 baguettes (30 min) or 80 loaves (45 min) of a single product. 5 minutes to load, 2 to unload |
| Door | Each time a deck is loaded or unloaded, every other bread load in the oven bakes 1 minute longer |
| Oven person | Loads or unloads one deck or oven at a time. More people can be set |
| Boxes | 20 croissants, 8 loaves or 10 baguettes. Flavors of one type can share a box; types cannot |
| Packers | The fewest (up to 4) that keep every load inside its freshness limit |
| Van | 160 boxes, 10 minutes to load, up to 2 trips |
| Split orders | Customers who allow it (La Boulangerie in the sample) can get an order on two trips. The first brings at least half of every product, before the shop's deadline. The rest may come until 10:00 AM |
| Missed stops | Flagged. If the window is late and the shop is close, the app suggests the car and still bakes the order |

All of these can be changed in the app.

### Limits

- Each solver has a time limit. Plans always obey the rules, but driving distance and freshness may not be the exact optimum.
- One traffic multiplier covers the whole night. Rush hour is not modeled separately.
- The two stages are not optimized jointly, so a different route could allow a slightly fresher plan.
- Croissants cool for the longest time any flavor ordered that day needs.

## Capacity test

The Capacity test page scales one day's orders up until no complete schedule can be found (`bakery/capacity.py`). It shows the most of each product that the current customers could get, which stage is the limit, and what extra packers, oven staff, ovens or van trips would add. It uses the quick simulator instead of the full bake solver, so results are "at least" this much, in steps of 5%.

## Data

Changes and plans are saved in `data/bakery.db` (SQLite).

| Environment variable | Effect |
|---|---|
| `DEMO_MODE=1` | Each visitor gets a private copy that disappears when they leave. Use this for a public demo |
| `DATABASE_URL` | Use another database, such as Postgres (also install `psycopg2-binary`) |

Drive times come from the public OSRM server and are cached. Addresses are looked up with the US Census geocoder. The sample data includes its drive times.

## Deploy on Streamlit Community Cloud

Push the project to GitHub, create an app that points to `app.py`, and add `DEMO_MODE = "1"` under Secrets.
