# Big Bird: planning a birding Big Year

Code for the CS 238 (Decision Making under Uncertainty, Stanford) final project by Emmanuel Zheng, Kunal Arora and
Lawrence Chen. The report is [`report/final_report.pdf`](report/final_report.pdf). A
[video demo](https://drive.google.com/file/d/1pZ3aprBo37aZl3zxCTlSPw7focLKzmJ-/view?usp=sharing) shows the website.

A Big Year is an attempt to see as many bird species as possible in one calendar year. Big Bird models it as a
finite-horizon MDP over the year and plans it by receding horizon at two levels. The continental level chooses which of
366 hubs across the US and Canada to visit, in which weeks and how to travel there. The regional level chooses each day's
outing among a hub's hotspots. Detection probabilities come from 28 million eBird checklists (2016–2024), and rare-bird
alerts are tracked as beliefs over whether the bird is still there. In simulations of the held-out year 2025, an average
birder with $30,000 following Big Bird sees ~563 species.

## Layout

| Folder | What it holds | Report |
|---|---|---|
| `bigbird/` | The planner as a library: detection tables (`inputs.py`, `area_tables.py`), outings (`outings.py`), the regional receding-horizon planner (`planner.py`), rare-bird beliefs (`alerts.py`), road times | Sec. 2–4 |
| `bigbird/continental/` | The continental planner: hubs, stays and trips, prices, the three-pass plan search | Sec. 2.1, 3.2, 4.1 |
| `bigbird/website/`, `bigbird/wording/` | The local website and every word it shows | Abstract, demo |
| `bigbird/screens/`, `bigbird/recommend.py` | The same planner screens as plain data and in the terminal | |
| `pipeline/` | Builds the tables from the eBird Basic Dataset and public price data; the hub catalog (`pipeline/hubs/`) | Sec. 3 |
| `experiments/` | The simulated Big Years, the baselines (greedy, paced greedy, random, home only, MCTS, ceiling) and the real-checklist replay | Sec. 4.2, 5 |
| `figures/` | One script per figure in the report, and `make_all.py` | All figures, Table D1 |
| `report/` | The report, its figures, and the saved results they are drawn from (`report/results/`) | |
| `deploy/` | The hosted demo for the course staff | |
| `bigbird/tests/`, `tests/` | Unit tests on a toy world; integration tests on real tables and in a browser | |

## Quick start

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -m "not slow"          # about 2 minutes, needs no eBird data
.venv/bin/python -m figures.make_all              # every report figure and Table D1, from report/results/
```

Below, `python` means `.venv/bin/python`.

## Running experiments

The experiments need the tables built from the eBird Basic Dataset (next section). The regional runs:

```bash
P=data/tables/bay_area_2016_2024; W=data/tables/bay_area_2025
python -m experiments.run compare --tables $P --world-tables $W --alerts \
    --profile experiments/profiles/stanford_car_budget.json --planners greedy,paced,horizon --years 64 --workers 8 \
    --out report/results/64years_400budget
BIGBIRD_MCTS_SIMULATIONS=8 python -m experiments.run compare --tables $P --world-tables $W --alerts \
    --profile experiments/profiles/stanford_car_budget.json --planners mcts --years 64 --workers 8 \
    --out report/results/mcts/mcts8_64years_400budget
python -m experiments.run budgets --tables $P --world-tables $W --alerts \
    --profile experiments/profiles/stanford_car_budget.json --years 64 --workers 8 --out report/results/64years_budget_sweep
```

The continental runs (8 years each):

```bash
python -m experiments.run_continental --model data/continental/aba_2016_2024 --world data/continental/aba_2025 \
    --profile experiments/profiles/aba_car_plane_30000.json --years 8 --seed 0 --workers 4 \
    --planners receding_horizon,ceiling,greedy,paced_greedy,random,home_only \
    --out report/results/continental_runs/aba_car_plane_30000_final_v7
python -m experiments.continental_report all       # the January 1 forecasts by budget and travel mode (Fig. 5c)
python -m experiments.real_year_lists --help       # real eBird ABA year lists (Fig. E1)
```

## Data

All of Big Bird's detection probabilities and rare-bird alerts come from the
[eBird Basic Dataset](https://science.ebird.org/en/use-ebird-data/download-ebird-data-products) (EBD) of the Cornell Lab
of Ornithology. eBird's terms let us use the EBD but not redistribute it. To build the tables yourself, take these three steps.

### 1. Download the EBD

Request access on eBird's [download page](https://ebird.org/data/download). Download these files, each with its sampling event data:

| For | Download | Our files |
|---|---|---|
| The Bay Area | A custom download of California (US-CA), January 2016 to December 2025 | `ebd_US-CA_201601_202512_smp_relSep-2026` |
| The continent | The United States and Canada files, and a custom download of St. Pierre and Miquelon (PM), which the ABA Area also includes | `ebd_US_smp_relOct-2026`, `ebd_CA_smp_relOct-2026`, `ebd_PM_201601_202512_smp_relOct-2026` |

Put them in `data/raw/`. Zip and tar files can remain compacted. Note that tables built from a later release will differ slightly from ours. 

### 2. Download the ABA Checklist

The continental model counts only species on the American Birding Association's
[ABA Checklist](https://www.aba.org/aba-checklist/), and treats species of ABA code 3 and above as rare birds, reached
only through alerts. Download its CSV (version
8.19), unzip it into `data/raw/aba_checklist_8.19/`, and turn it into the format required for our code:

```bash
python -m pipeline.aba_codes data/raw/aba_checklist_8.19/ABA_Checklist-8.19.csv --out data/raw/aba_codes.csv
```

Note that eBird and the ABA name a few species differently; `pipeline/aba_codes.py` describes how `--species-names` matches
them.

### 3. Build the tables

```bash
# The Bay Area, about 9 minutes per folder. The 2025 and 2016-2025 tables use the 2016-2024 hotspots.
R=data/raw/ebd_US-CA_201601_202512_smp_relSep-2026/ebd_US-CA_201601_202512_smp_relSep-2026
python -m pipeline.build_tables $R.txt.zip ${R}_sampling.txt data/tables/bay_area_2016_2024 --first-year 2016 --last-year 2024
python -m pipeline.build_tables $R.txt.zip ${R}_sampling.txt data/tables/bay_area_2025 --first-year 2025 --last-year 2025 \
    --hotspots-from data/tables/bay_area_2016_2024/hotspots.csv
python -m pipeline.build_tables $R.txt.zip ${R}_sampling.txt data/tables/bay_area_2016_2025 --first-year 2016 --last-year 2025 \
    --hotspots-from data/tables/bay_area_2016_2024/hotspots.csv

# The continent. First, cut each observations file down to the columns and years the builder reads
# (the US file is about 140 GB gzipped).
for c in US CA; do
    python -m pipeline.slim_ebd data/raw/ebd_${c}_smp_relOct-2026.tar --out data/raw/slim/ebd_${c}_2016_2025_slim_relOct-2026.txt.gz
done
python -m pipeline.slim_ebd data/raw/ebd_PM_201601_202512_smp_relOct-2026.zip \
    --out data/raw/slim/ebd_PM_2016_2025_slim_relOct-2026.txt.gz

# Then one folder per span of years, each with a tables folder per hub:
# aba_2016_2024 is the planner's model, aba_2025 the held-out world, and aba_2016_2025 the website's.
python -m pipeline.build_hub_tables --sampling data/raw/ebd_*_smp_relOct-2026.* --observations data/raw/slim/*.txt.gz \
    --aba-codes data/raw/aba_codes.csv --aba-countable-only --out data/continental/aba_2016_2024 --first-year 2016 --last-year 2024
python -m pipeline.build_hub_tables --sampling data/raw/ebd_*_smp_relOct-2026.* --observations data/raw/slim/*.txt.gz \
    --aba-codes data/raw/aba_codes.csv --aba-countable-only --out data/continental/aba_2025 --first-year 2025 --last-year 2025 \
    --hotspots-from data/continental/aba_2016_2024
python -m pipeline.build_hub_tables --sampling data/raw/ebd_*_smp_relOct-2026.* --observations data/raw/slim/*.txt.gz \
    --aba-codes data/raw/aba_codes.csv --aba-countable-only --out data/continental/aba_2016_2025 --first-year 2016 --last-year 2025

# Road times from openrouteservice, with a free key in ORS_API_KEY. Without them, a leg is 1.3 times the straight line.
python -m pipeline.fetch_travel_times --tables data/tables/bay_area_2016_2024
```

The price inputs are public, so they are in the repository: BTS DB1B fare pairs (`data/flights/`), EIA and
Statistics Canada gas prices (`data/gas/`, `data/raw/gas/`), and GSA and DTMO lodging rates (`data/raw/lodging/`).
`pipeline/build_prices.py` turns them into `bigbird/continental/prices/`.

## The website

With the tables in `data/tables/bay_area_2016_2025` and `data/continental/aba_2016_2025`:

```bash
python -m bigbird.website                    # then open http://127.0.0.1:8000
python -m bigbird.website --date 2025-11-10  # pretend today is that day
python -m bigbird.website.demo --moment january    # the demo birder on Jan 5 (other demo moments are trip-week, on-trip, seattle)
```

Set up a home, a budget and a year list, or try the demo birder. Four tabs:
- **Year:** the species expected by Dec 31 and the rest of the year, week by week, with the trips the continental
  planner chose.
- **Next:** the next outing or trip day, replanned from what you've seen and the hours left.
- **Alerts:** rare birds reported near you, each with the chance it is still there and whether to chase it.
- **My Setup:** home, travel, money, and the calendar of free and busy days.

The setup is saved in `data/my_setup.json`. The map tiles come from OpenFreeMap; everything else runs offline!

## Tests

```bash
python -m pytest -m "not slow"     # unit tests on a toy world (bigbird/tests) and the pipeline's own tests
python -m pytest                   # everything!
python -m playwright install chromium webkit   # once, for the browser tests
ruff format --check . && ruff check .
```

## Data and licenses

The code is under the MIT License (`LICENSE`).
