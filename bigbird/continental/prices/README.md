# Price tables

The travel prices of the continental planner (report Sec. 3.2), read by `bigbird/continental/prices.py`. A profile uses
them with `"prices": "default"` (this folder) or the name of another folder; without that setting the planner uses the
single assumed prices in `bigbird/inputs.py`.

| File | What | Source |
|---|---|---|
| `airports.json` | each hub's airport (286 airports for the 366 hubs) | OurAirports (public domain), written by `pipeline/build_fares.py` |
| `airfares.csv` | one-way fares between every two hub airports | BTS DB1B Market, 2024 Q3 to 2025 Q2 (`pipeline/aggregate_db1b.py`, then `pipeline/build_fares.py`). Pairs with enough tickets use them, blended with a fitted fare model when thin; the rest come from the model. 29 pairs to or within Canada, Saint-Pierre and bush Alaska come from Google Flights quotes (`pipeline/quotes/fare_quotes.csv`), scaled to DB1B's level |
| `gas.csv` | regular gasoline by region, $ a gallon, the 2023 to 2025 average | EIA weekly retail prices and Statistics Canada table 18-10-0001-01, at 0.73 US$ per Canadian $ (`pipeline/build_gas.py`). Alaska and Hawaii use the West Coast without California; Saint-Pierre uses Newfoundland |
| `rental_survey.csv` | rental car day rates by US airport and season, unscaled | Cheapcarrental.com's surveys of 100 US airports (`pipeline/build_prices.py rental`) |
| `rental.csv` | a rental car's day by airport and season, on a week's basis | 7-day quotes at 21 Canadian, Alaskan, Hawaiian and Saint-Pierre airports and 8 calibration airports (`pipeline/quotes/rental_quotes.csv`); the survey scaled by the median quote / survey ratio at the calibration airports (`pipeline/build_prices.py rental-quotes`) |
| `hub_places.csv` | each lower-48 hub's city and county, to look up its lodging | `pipeline/hubs/make_catalog.py` |
| `hub_places_oconus.csv` | the DTMO locality of each hub outside the lower 48 | chosen by hand |
| `lodging.csv` | lodging and meals a night, by hub and month | DTMO's per diem files: GSA's FY2027 CONUS rates and the OCONUS rates for Alaska, Hawaii and Canada (`pipeline/build_prices.py lodging-dtmo`) |
| `access_costs.csv` | what reaching a hub costs besides the fare (tours, ferries, permits), once per arrival | operators' published prices, with each row's `source` and `as_of`. Gambell's ATV hire is assumed (no published rate) |

## Rebuilding

```bash
python -m pipeline.aggregate_db1b --raw data/raw/db1b --out data/flights/db1b_pairs.csv
python -m pipeline.build_fares --pairs data/flights/db1b_pairs.csv --airports data/flights/hub_airports.csv \
    --out data/flights --label "BTS DB1B 2024Q3-2025Q2" --quotes pipeline/quotes/fare_quotes.csv
cp data/flights/airfares.csv data/flights/airports.json bigbird/continental/prices/

python -m pipeline.build_gas --eia data/raw/gas/PET_PRI_GND_A_EPMR_PTE_DPGAL_W.xls \
    --statcan data/raw/gas/18100001.csv --out bigbird/continental/prices

python -m pipeline.build_prices rental --surveys spring.txt summer.txt fall.txt winter.txt --ourairports airports.csv
python -m pipeline.build_prices rental-quotes --quotes pipeline/quotes/rental_quotes.csv

python -m pipeline.build_prices lodging-dtmo --conus data/raw/lodging/conus2027a.xls --oconus data/raw/lodging/ovs26-11.xls
```

## What the numbers are

- A fare is the average paid on that pair (DB1B is a 10% ticket sample), one way, not a price you can book.
- A rental's day is the cheapest car at the airport in that season. A whole rental is priced at its pickup airport and month.
- With these tables a car costs its gas only, at the profile's `vehicle_mpg`. Without them it costs the all-in rate a
  kilometre of `bigbird/inputs.py`.
- Lodging is the per diem ceiling for the place and month, scaled by the profile's `lodging_style`. `price_scale` in the
  profile multiplies every travel price.
