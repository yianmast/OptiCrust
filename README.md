<img src="assets/logo.svg" alt="OptiCrust" height="52">

**A nightly planner for a wholesale bakery. It decides the delivery routes, then works backwards to schedule every
oven, packer and van trip so the bread leaves fresh and arrives on time.**

**[Open the live app](https://opticrust-demo-mastoras.streamlit.app/)** and pick an example from the **Demo** menu.

![One night's plan: ovens, oven person, packer and van on a single timeline](docs/images/plan.png)

## The problem

A bakery supplies about 30 cafes, shops and restaurants across Chicago with one van, or a second one on busy days. Most customers gave the bakery a
key and need their order before opening. Others only accept deliveries while staff are there.

Every decision affects the next one. The routes decide when each vehicle must leave. That decides when bread must be packed,
cooled and out of the oven. But the ovens are small, one person loads them, and opening the bread oven slows down
everything still baking. Bake too late and customers wait. Bake too early and the bread is hours old when it leaves.

OptiCrust plans the whole night in about 20 seconds.

## Where it comes from

I used to work at a bakery with this problem, and a similar solution was put to work there:

- **On-time delivery went from 75% to 95%.**
- **Workers and ovens spent fewer hours idle.**
- **Less was spent on salaries**, because we knew exactly how many people we needed, and for how long.

OptiCrust is a separate, public version of that idea. The results below come from sample data, not from that bakery.

## What it does

1. **Plans the routes** for a mixed fleet, inside every delivery window. You choose which vehicles are available each day,
   and each has its own size, loading time and number of trips.
2. **Schedules the ovens** minute by minute: loading, baking, unloading and cooling.
3. **Schedules the packers**, using as few as possible.
4. **Splits large orders** over two trips when that helps, with at least half of every product on the first.
5. **Delivers part of an order when the whole does not fit**, for customers who allow it. They get at least half of every
   product in time to open. The rest is baked, packed and flagged for an expedite, with the latest time to leave.
6. **Flags what still does not fit**, and says when a car could deliver it instead.
7. **Prints the work**: a driver sheet, a baker sheet, and a schedule for each packer.
8. **Tests capacity**: how much more the bakery could sell, and what is worth adding first.

### Three examples to try

The **Demo** menu in the sidebar opens each one with a finished plan. Changes you make there stay in the demo.

| Example | What it shows |
|---|---|
| Regular Saturday | 294 boxes. The big van delivers everything in two trips |
| Big Saturday: needs an expedite | 377 boxes and only the big van. Every shop opens with bread, and the rest is flagged |
| Big Saturday: with the mini van | The same 377 boxes with a second vehicle. Everything arrives on time |

**Too much for one van.** Two orders are delivered in part, and the plan says what to expedite and when to leave:

![A plan with two partial orders and their expedite instructions](docs/images/expedite.png)

**The same day with a mini van.** Each vehicle has its own trips on the timeline:

![A plan for two vehicles, with their trips and the oven timeline](docs/images/minivan.png)

| Routes for two vehicles | Capacity test |
|---|---|
| ![Trips of the big van and the mini van on a map of Chicago](docs/images/routes.png) | ![What limits the bakery, and what one more of each resource adds](docs/images/capacity.png) |

## Results

Sample week, planned with the default settings. Every customer is served inside their window every day, and nothing
waits longer than the 5-hour freshness limit.

| | Mon | Tue | Wed | Thu | Fri | Sat | Sun |
|---|---|---|---|---|---|---|---|
| Stops | 24 | 26 | 27 | 27 | 28 | 25 | 23 |
| Boxes | 119 | 127 | 126 | 129 | 147 | 294 | 286 |
| Van trips | 1 | 1 | 1 | 1 | 1 | 2 | 2 |
| Oven loads | 15 | 16 | 15 | 16 | 17 | 34 | 36 |
| Baking starts | 12:17 AM | 12:14 AM | 11:35 PM | 12:08 AM | 12:08 AM | 10:37 PM | 10:12 PM |
| Croissants, oven to van (average) | 89 min | 89 min | 88 min | 94 min | 103 min | 97 min | 100 min |

**When one van is not enough.** With 25% larger orders on Saturday, 377 boxes do not fit in two trips of 160. The
planner still gets bread to every shop:

| Vehicles available | Delivered on time | To expedite | Customers missed |
|---|---|---|---|
| Big van (160 boxes), whole orders only | 317 boxes | none | 1 |
| Big van, partial orders allowed | 320 boxes | 57 boxes for 2 shops | 0 |
| Big van and mini van (60 boxes) | 377 boxes | none | 0 |

The solvers stop at a time limit, so another run can differ, usually by a few minutes.

> **About the data.** I live in Chicago and picked the shops from my own experience of the city, to make the map realistic.
> They are assumptions, not a real customer list. The orders, delivery windows, access types and schedules are made up too,
> and nothing here represents real data from any business.

### Compared with a simple plan

What would a careful dispatcher do by hand? Drive to the nearest open shop that can still be served on time, fill the van,
and bake everything in one go. I ran that plan on the same week, with the same rules. The tougher version also starts
baking at the best possible time, which is hard to work out by hand.

| Whole week, 180 deliveries | Simple, baking from 7 PM | Simple, best start time | OptiCrust | Against the tougher one |
|---|---|---|---|---|
| Driving | 1,229 min | 1,229 min | **1,102 min** | 10% less |
| Time on the road | 43.9 h | 43.9 h | **39.3 h** | 10% less |
| Bread age when it leaves (average) | 319 min | 115 min | **87 min** | 24% fresher |
| Late or missed deliveries | 0 | 0 | 0 | the same |

On normal days a simple plan is also on time, because drive times here are assumed to be exact. The difference in service
shows when the van is full. On the Saturday with 25% larger orders:

| | Simple plan | OptiCrust |
|---|---|---|
| Shops that get bread on time | 22 of 25 | **25 of 25** |
| Shops that get nothing | 3 | **0** |
| Orders completed by an expedite | none planned | 2 |

Run it yourself with `python -m bakery.baseline`.

### What I learned from the model

- **Delivery is the bottleneck, not the kitchen.** On Saturday the bakery could sell only about 5% more boxes. A mini van
  adds 59 boxes and a third trip for the big van adds 50. A packer adds none, and an oven or a baker only 11.
- **Some investments only pay off together.** On Saturday, one more croissant oven lets the bakery bake 76 more boxes,
  and one more person to load the ovens adds 102. Both together add 244.
- **One packer is enough**, even at the largest order the bakery can deliver. The model is allowed up to four.
- **A good heuristic can still be wrong.** My first router put late stops on trip 1, which blocked trip 2 and dropped
  the biggest customers on four of seven days. An exact formulation served everyone.
- **More options can make a time-limited solver worse.** With a mini van available, the first version drove 38 minutes more
  than without it. Now the largest vehicle is planned alone first, and the full fleet starts from that answer.

## How it works

```mermaid
flowchart LR
    A[Orders, customers<br>and drive times] --> B[Stage 1<br>Routes]
    B -->|trips and stop order| C[Stage 2<br>Ovens and packing]
    C -->|earliest possible departures,<br>if baking is too slow| B
    C --> D[Independent check]
    D --> E[Driver, baker<br>and packer sheets]
```

One model for everything would be very large, so the problem is split in two. Stage 1 fixes which vehicle
serves whom, on which trip and in what order. Stage 2 fixes everything else, including the exact departure times. If the ovens cannot keep up, Stage 2
reports the earliest departures it can support and Stage 1 plans again, up to five times.

Both stages are solved with the CP-SAT solver in [Google OR-Tools](https://developers.google.com/optimization).

## The mathematical model

All times are whole minutes. The notation $`[A]`$ equals 1 if $`A`$ is true and 0 otherwise. An arrow $`\Rightarrow`$ means the
constraint applies only when the left side is true.

### Stage 1: routes

A multi-trip vehicle routing problem with a mixed fleet, time windows, optional customers, and split or partial orders.

**Sets**

| Symbol | Meaning |
|---|---|
| $`N`$ | Customers |
| $`S \subseteq N`$ | Customers who accept a split or partial order. Each has a second, optional visit $`i'`$ |
| $`V`$ | Visits: all of $`N`$, plus $`i'`$ for every $`i \in S`$. The base is $`0`$ |
| $`F`$ | Vehicles available that day |
| $`R`$ | All trips that could be made. $`R_f \subseteq R`$ are the trips of vehicle $`f`$, in order |

**Parameters**

| Symbol | Meaning | Default |
|---|---|---|
| $`\tau_{uv}`$ | Drive time from $`u`$ to $`v`$ | Road network × 1.3 |
| $`s_v`$ | Time at the stop | 5 |
| $`b_i`$ | Boxes ordered by customer $`i`$ | |
| $`m_i`$ | Fewest boxes in a first delivery: at least half of every product | |
| $`[a_v, c_v]`$ | Delivery window. A second delivery may arrive until 10:00 AM | |
| $`\beta`$ | Safety margin before each deadline | 10 |
| $`Q_r,\ L_r`$ | Capacity in boxes and loading time of the vehicle that makes trip $`r`$ | Big van 160, 10. Mini van 60, 5 |
| $`t_{\min},\ t_{\max}`$ | Earliest departure and latest return | 12 AM, 12 PM |
| $`\rho_r`$ | Earliest departure of trip $`r`$ that baking allows, from Stage 2 | none at first |
| $`M_i`$ | Penalty for missing customer $`i`$ | 100,000, or 90,000 if a car could go |

Boxes are counted per product family $`\phi`$, because families cannot share a box. With $`d_{ip}`$ pieces of product $`p`$
ordered and $`\kappa_\phi`$ pieces per box:

```math
b_i = \sum_{\phi} \left\lceil \frac{1}{\kappa_\phi} \sum_{p \in \phi} d_{ip} \right\rceil
\qquad
m_i = \sum_{\phi} \left\lceil \frac{1}{\kappa_\phi} \sum_{p \in \phi} \left\lceil \frac{d_{ip}}{2} \right\rceil \right\rceil
```

**Decision variables**

| Symbol | Meaning |
|---|---|
| $`x_{uv}^r \in \{0,1\}`$ | Trip $`r`$ drives from $`u`$ to $`v`$ |
| $`y_v^r \in \{0,1\}`$ | Visit $`v`$ is on trip $`r`$ |
| $`z_r \in \{0,1\}`$ | Trip $`r`$ is used |
| $`\gamma_f \in \{0,1\}`$ | Vehicle $`f`$ is used |
| $`q_v \ge 0`$ | Boxes delivered at visit $`v`$ |
| $`e_i \ge 0`$ | Boxes of customer $`i`$ left for an expedite |
| $`\eta_i \in \{0,1\}`$ | Customer $`i`$ gets a partial order |
| $`\zeta_i \in \{0,1\}`$ | The order of customer $`i`$ is split over two visits: $`\zeta_i = \sum_r y_{i'}^r`$ |
| $`T_v`$ | Arrival time at visit $`v`$ |
| $`D_r,\ B_r`$ | Departure and return of trip $`r`$ |

**Objective**

Serve as many customers as possible, then drive as little as possible. An extra trip must save more than 10 minutes of
driving. Another vehicle needs another driver, so it must save an hour. A split order
means a second visit, so it must save half an hour, unless the order would not fit otherwise. A partial order is much better than a missed customer, but
worse than any extra driving. Less time on the road breaks ties.

```math
\min \; \sum_{i \in N} M_i \Big(1 - \sum_{r \in R} y_i^r\Big)
\; + \; 10 \sum_{r \in R} \sum_{u,v} \tau_{uv} \, x_{uv}^r
\; + \; 100 \sum_{r \in R} z_r
\; + \; 600 \sum_{f \in F} \gamma_f
\; + \; \sum_{i \in S} (300 \, \zeta_i + 10000 \, \eta_i + 20 \, e_i)
\; + \; \sum_{r \in R} (B_r - D_r)
```

**Constraints**

Each visit happens at most once, and the vehicle that arrives also leaves:

```math
\sum_{r \in R} y_v^r \le 1 \quad \forall v \in V
\qquad\qquad
\sum_{u} x_{uv}^r = \sum_{u} x_{vu}^r = y_v^r \quad \forall v \in V,\ r \in R
```

Used trips start and end at the base. Each vehicle makes its first trip before its second:

```math
\sum_{v \in V} x_{0v}^r = \sum_{v \in V} x_{v0}^r = z_r \quad \forall r \in R
\qquad\qquad
z_{r+1} \le z_r \le \gamma_f \quad \forall r,\, r{+}1 \in R_f
```

Vehicle capacity:

```math
\sum_{v \in V} q_v \, y_v^r \le Q_r \quad \forall r \in R
```

Time passes while driving and delivering. This also rules out loops that skip the base:

```math
\begin{aligned}
x_{0v}^r = 1 &\Rightarrow T_v \ge D_r + \tau_{0v} \\
x_{uv}^r = 1 &\Rightarrow T_v \ge T_u + s_u + \tau_{uv} \\
x_{v0}^r = 1 &\Rightarrow B_r \ge T_v + s_v + \tau_{v0}
\end{aligned}
```

Delivery windows, with the safety margin:

```math
a_v \le T_v \le c_v - \beta - s_v \quad \forall v \in V \text{ that is visited}
```

A vehicle returns and is loaded again before its next trip. Every trip stays inside the working hours and never leaves before
the bread is ready:

```math
D_{r+1} \ge B_r + L_{r+1} \quad \forall r,\, r{+}1 \in R_f
\qquad
D_r \ge \max(t_{\min}, \rho_r)
\qquad
B_r \le t_{\max}
```

Split and partial orders. The first delivery has at least $`m_i`$ boxes. The rest either comes later, on another trip or
vehicle, or is left for an expedite:

```math
\begin{aligned}
q_i &= b_i && \forall i \in N \setminus S \\
q_i + q_{i'} + e_i &= b_i, \quad q_i \ge m_i && \forall i \in S \\
\eta_i &\le e_i \le b_i \, \eta_i && \forall i \in S \\
\textstyle\sum_r y_{i'}^r + \eta_i &\le \textstyle\sum_r y_i^r && \forall i \in S \\
\textstyle\sum_r y_{i'}^r = 0 &\Rightarrow q_{i'} = 0 && \forall i \in S \\
\textstyle\sum_r y_{i'}^r = 1 &\Rightarrow q_{i'} \ge 1, \;\; T_{i'} \ge T_i + s_i && \forall i \in S \\
y_i^r + y_{i'}^r &\le 1 && \forall i \in S,\ r \in R
\end{aligned}
```

The fourth line means an order has at most one follow-up, and never without a first delivery.

*In the code*, trips are not a separate index. The base is copied once per trip and the whole night, for all vehicles, is one
`AddCircuit` constraint, with a self-loop for a skipped visit. Capacity is tracked by adding up boxes along the route, which keeps the
model linear.

### Stage 2: ovens and packing

A scheduling problem with limited resources. The stops of each trip, $`v_1^r, \dots, v_{n_r}^r`$, are now fixed.
Orders for a car or an expedite count as one more trip, with a fixed pick-up time (8:00 AM, or earlier if a deadline needs it).

**Sets**

| Symbol | Meaning |
|---|---|
| $`G`$ | Kinds of load: all croissants together, or a single bread product |
| $`K_g`$ | Possible oven loads of kind $`g`$. $`K`$ is all of them |
| $`K^C,\ K^B`$ | Loads for the croissant ovens and for the bread oven |

**Parameters** (for a load $`k`$, by its product family)

| Symbol | Meaning | Croissants | Loaves | Baguettes |
|---|---|---|---|---|
| $`U_k`$ | Pieces per oven or deck | 180 | 80 | 100 |
| $`\ell_k`$ | Minutes to load | 2 | 5 | 5 |
| $`p_k`$ | Minutes to bake | 30 | 45 | 30 |
| $`o_k`$ | Minutes to unload | 2 | 2 | 2 |
| $`c_k`$ | Minutes to cool | 10 | 10 | 10 |
| $`\sigma_k`$ | Seconds to pack a box | 20 | 10 | 10 |
| $`\kappa_k`$ | Pieces per box | 20 | 8 | 10 |
| $`A_k`$ | Freshness limit, oven to departure | 300 | 300 | 300 |

| Symbol | Meaning | Default |
|---|---|---|
| $`n_{gr}`$ | Pieces of kind $`g`$ needed for trip $`r`$ | |
| $`w_{kr}`$ | Packing seconds per piece: $`\sigma_k`$ × boxes ÷ pieces, for that family on trip $`r`$ | |
| $`C,\ J`$ | Croissant ovens and bread decks | 2, 4 |
| $`W`$ | People loading the ovens | 1 |
| $`\bar P`$ | Most packers | 4 |
| $`\delta`$ | Extra baking minutes per door opening | 1 |
| $`t_0`$ | Time the ovens open | 7 PM |

**Decision variables**

| Symbol | Meaning |
|---|---|
| $`\lambda_k \in \{0,1\}`$ | Load $`k`$ is used |
| $`\alpha_k,\ \omega_k`$ | Loading starts, and baking ends |
| $`q_{kr} \ge 0`$ | Pieces in load $`k`$ for trip $`r`$ |
| $`z_{kr} \in \{0,1\}`$ | Load $`k`$ serves trip $`r`$ |
| $`\pi_{kr},\ \mathrm{dur}_{kr}`$ | Packing start and duration |
| $`\mathrm{age}_{kr},\ \mathrm{over}_{kr} \ge 0`$ | Age at departure, and minutes over the freshness limit |
| $`h_k`$ | Door openings while load $`k`$ is in the bread oven |
| $`P`$ | Packers |
| $`D_r,\ B_r,\ T_v`$ | Departure, return and arrival times, decided again here |

**Objective**

```math
\min \;
\underbrace{5000\,P}_{\text{packers}}
+ \sum_{k,r} \big( \underbrace{200\,\mathrm{over}_{kr}}_{\text{too old}} + \underbrace{\mathrm{age}_{kr}}_{\text{age}} \big)
+ \underbrace{30 \sum_{k} \lambda_k}_{\text{oven loads}}
+ \underbrace{5\,|\Theta|}_{\text{door openings}}
+ \sum_{r} \big( \underbrace{2\,(B_r - D_r)}_{\text{time on the road}} - \underbrace{D_r}_{\text{leave late}} \big)
```

$`\Theta`$ is the set of moments when the bread oven door is opened, defined below. The model is solved with $`P = 1`$ first,
then 2, and so on. It stops at the first number of packers that keeps everything fresh ($`\sum \mathrm{over}_{kr} = 0`$).

**Constraints**

Bake exactly what is ordered, without overfilling an oven:

```math
\sum_{k \in K_g} q_{kr} = n_{gr} \quad \forall g, r
\qquad
\sum_{r} q_{kr} \le U_k \, \lambda_k \quad \forall k
\qquad
z_{kr} \le q_{kr} \le U_k \, z_{kr} \quad \forall k, r
```

A croissant batch takes a fixed time. A bread load bakes longer each time the door opens for another deck:

```math
\begin{aligned}
\omega_k &= \alpha_k + \ell_k + p_k && \forall k \in K^C \\
\omega_k &= \alpha_k + \ell_k + p_k + \delta \, h_k && \forall k \in K^B
\end{aligned}
```

```math
\Theta = \bigcup_{j \in K^B:\, \lambda_j = 1} \{ \alpha_j, \omega_j \}
\qquad
h_k = \big| \{ t \in \Theta : \alpha_k < t < \omega_k \} \big|
```

At every minute $`t`$, there is room in the ovens, and someone free to load or unload them:

```math
\begin{aligned}
\sum_{k \in K^C} \lambda_k \, [\, \alpha_k \le t < \omega_k + o_k \,] &\le C \\
\sum_{k \in K^B} \lambda_k \, [\, \alpha_k \le t < \omega_k + o_k \,] &\le J \\
\sum_{k \in K} \lambda_k \, \big( [\, \alpha_k \le t < \alpha_k + \ell_k \,] + [\, \omega_k \le t < \omega_k + o_k \,] \big) &\le W
\end{aligned}
```

Pack after cooling, and finish before the vehicle is loaded. For every $`k, r`$ with $`z_{kr} = 1`$:

```math
\pi_{kr} \ge \omega_k + o_k + c_k
\qquad
\mathrm{dur}_{kr} = \left\lceil \frac{w_{kr} \, q_{kr}}{60} \right\rceil
\qquad
\pi_{kr} + \mathrm{dur}_{kr} \le D_r - L_r
```

There are enough packers at every minute $`t`$:

```math
\sum_{k,r} z_{kr} \, [\, \pi_{kr} \le t < \pi_{kr} + \mathrm{dur}_{kr} \,] \le P \le \bar P
```

Freshness:

```math
z_{kr} = 1 \Rightarrow \mathrm{age}_{kr} \ge D_r - \omega_k
\qquad\qquad
\mathrm{over}_{kr} \ge \mathrm{age}_{kr} - A_k
```

Nothing is loaded before the ovens open: $`\alpha_k \ge t_0`$. The trips keep the order from Stage 1, with $`v_0^r = v_{n_r+1}^r = 0`$
the base:

```math
\begin{aligned}
T_{v_1^r} &\ge D_r + \tau_{0, v_1^r} \\
T_{v_{j+1}^r} &\ge T_{v_j^r} + s_{v_j^r} + \tau_{v_j^r, v_{j+1}^r} && j = 1, \dots, n_r - 1 \\
B_r &= T_{v_{n_r}^r} + s_{v_{n_r}^r} + \tau_{v_{n_r}^r, 0} \\
a_v &\le T_v \le c_v - \beta - s_v \\
D_{r+1} &\ge B_r + L_{r+1} \;\; \text{(same vehicle)}, \qquad D_r \ge t_{\min}, \qquad B_r \le t_{\max} \\
T_{i'} &\ge T_i + s_i && \text{if the order of } i \text{ is split}
\end{aligned}
```

*In the code*, the "at every minute" rules are `AddCumulative` constraints. Door openings are an ordered list of moments
$`\theta_1 < \theta_2 < \dots`$. If load $`k`$ goes in at opening $`m`$ and comes out at opening $`n`$, then
$`h_k = n - m - 1`$, so counting openings becomes a simple subtraction.

### Feedback between the stages

If Stage 2 has no solution, it is solved once more without delivery windows and with a different objective:

```math
\min \sum_{r} D_r
```

The departures $`D_r^*`$ it finds are the earliest the bakery can manage. Stage 1 then plans again with
$`\rho_r \leftarrow \max(\rho_r, D_r^*)`$.

### Making it fast and trustworthy

- **A starting plan.** CP-SAT begins from a quick minute-by-minute simulation (`starter.py`) and improves it. Without it,
  the largest days ran out of time.
- **An independent check.** `verify.py` replays every finished plan against the bakery's rules. It shares no code with the
  solvers, so a mistake in a model cannot hide itself.

### Capacity test

The test grows one day's orders in steps of 5% and keeps the largest size for which it finds a complete schedule.
Only whole orders count, so the result never relies on an expedite. It uses
the quick simulation instead of Stage 2, so its answers are safe: the bakery can handle at least that much. A test in
the suite confirms it with the full planner.

## Limits

- Plans always obey the rules, but the solvers have a time limit, so they may not be the exact optimum.
- Splitting the problem in two means a different route could allow a slightly fresher plan.
- One traffic factor covers the whole night. The morning rush is not modeled separately.
- Every vehicle has its own driver, and all vehicles share the same working hours.

## Run it

Needs Python 3.10 or newer.

```
git clone https://github.com/yianmast/OptiCrust.git
cd OptiCrust
python -m venv .venv
.venv\Scripts\activate          # on macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The sample customers, a week of orders and all drive times are included. Pick a day in the sidebar and select **Make plan**.

To run the 67 tests:

```
pip install pytest
pytest
```

## Project structure

```
app.py                 Streamlit screens
bakery/
  core.py              Defaults, time helpers, boxes and split orders
  routing.py           Stage 1: routes
  baking.py            Stage 2: ovens and packing
  starter.py           Quick simulation that starts Stage 2
  planner.py           Runs both stages and the feedback
  verify.py            Independent check of a finished plan
  capacity.py          Capacity test
  demos.py             Examples in the demo menu
  baseline.py          The simple plan used for comparison
  travel.py            Drive times and address lookup
  store.py             Database
  reports.py           Tables, charts and the map
data/seed/             Sample customers, orders, drive times and demo plans
tests/                 Solvers, checker, capacity test and every screen
```

## Data and deployment

Orders, settings and plans are saved in SQLite (`data/bakery.db`). Drive times come from the public
[OSRM](https://project-osrm.org) server and are cached. New addresses are looked up with the US Census geocoder. The map
uses OpenStreetMap.

To publish it on Streamlit Community Cloud, create an app that points to `app.py`. Every visitor there gets a private copy of
the sample bakery, so nobody can change what others see.

After changing the models, the default settings or the sample data, rebuild the demo plans with `python -m bakery.demos`.

| Setting | Effect |
|---|---|
| `DEMO_MODE=1` | Every visitor gets a private copy that disappears when they leave. Automatic on Streamlit Community Cloud; `0` turns it off |
| `DATABASE_URL` | Uses another database, such as Postgres. Also install `psycopg2-binary` |

## Built with

Python, Google OR-Tools (CP-SAT), Streamlit, Plotly, pandas and SQLAlchemy.
