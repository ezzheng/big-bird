# Price quotes collected by hand

Two gaps in the price tables (`bigbird/continental/prices/README.md`, report Sec. 3.2) have no free data source, so they
are filled with quotes from booking sites, collected in November 2026 (Kayak and Google Flights):

- **`rental_quotes.csv`: rental cars** at the 13 Canadian hub airports, Saint-Pierre, and the Alaska and Hawaii airports the
  Cheapcarrental.com surveys skip. Without the quotes these would get the profile's assumed $55 a day (Canada, Saint-Pierre)
  or the season's mean of the 100 surveyed US airports ($55-73).
- **`fare_quotes.csv`: airfares** to and within Canada, Saint-Pierre, and bush Alaska. DB1B has US domestic tickets only, so
  without the quotes every one of the 1,197 pairs with a Canadian or Saint-Pierre airport would come from the distance model
  with no airport effect, and bush pairs would be far too cheap (Anchorage - St. Paul $242, Anchorage - Gambell $237, one way).

Each file also has **calibration rows** at airports or routes that already have real data (the surveys, DB1B). A quote is a
list price on one date; a survey or DB1B number is something else (a season's average, or what travellers paid over a
year). The calibration rows measure that ratio, so the quotes can be put on the same footing as the rest of the table.

## How to quote

Use one site for every row of a file (and name it in `site`), in one sitting if you can, logged out or in a private window.
Write `quoted_on` as YYYY-MM-DD (the earliest rows give only the month, 2026-11). Leave a cell empty if there is nothing to
book (no rental desk, no flight that day) and say so in `note`.

**Rental cars**: the cheapest car of any class, picked up and returned at the airport, 7 days, with taxes and fees (the total
the site shows before extras; no insurance add-ons). Enter the 7-day total in US dollars (`*_total_usd`); if the site shows
Canadian dollars, enter the total in `*_total_shown` and the currency in `currency_shown` instead, and leave `*_total_usd`
empty. Rentals are priced on a week's basis because the planner's rentals last days to weeks.

| Season | Pick up | Return |
|---|---|---|
| winter | Wed 2027-01-13 | Wed 2027-01-20 |
| spring | Wed 2027-04-14 | Wed 2027-04-21 (not quoted: the mean of winter and summer) |
| summer | Wed 2027-07-14 | Wed 2027-07-21 |
| fall   | Wed 2027-10-13 | Wed 2027-10-20 (not quoted: the same) |

**Fares**: the cheapest one-way economy fare that includes a carry-on bag (not "basic economy" if the site separates it), any
number of stops, in US dollars, on each of the two dates: Wed 2027-02-17 and Wed 2027-06-16. Write the airline(s) and stops of
the June fare.

Export from Numbers with File > Export To > CSV: the builders read the .csv.

## Using them

```bash
python -m pipeline.build_prices rental-quotes --quotes pipeline/quotes/rental_quotes.csv
python -m pipeline.build_fares --pairs data/flights/db1b_pairs.csv --airports data/flights/hub_airports.csv \
    --out data/flights --label "BTS DB1B 2024Q3-2025Q2" --quotes pipeline/quotes/fare_quotes.csv
cp data/flights/airfares.csv data/flights/airports.json bigbird/continental/prices/
```

`build_fares` writes four files into `--out`; only `airfares.csv` and `airports.json` belong in the prices folder. What each
step does with the quotes is in the docstrings of `pipeline/build_prices.py` (`build_rental_quotes`) and
`pipeline/build_fares.py`.

## Notes on particular rows

- Nome, Utqiagvik, Unalaska, Churchill and Saint-Pierre rentals come from local outfits, since Kayak had nothing there.
- Calibration rentals are at SFO, PHX, DEN, BOS, SEA, ORD, MSP and ANC.
- Miami is left out: $28 a week in both seasons from a Priceline deal, a real price but a promotion, 0.07 of the survey where
  the other airports are 0.4-0.7. As a calibration row it would make every US winter rental 4% cheaper (median 0.479 against
  0.497), and as a quote it would price Miami at $4 a day.
- Anchorage - St. Paul is $459 on both dates (the distance model had $242); Halifax - Saint-Pierre is $293 in June.

Access costs (`bigbird/continental/prices/access_costs.csv`):

- **St. Paul**: St. Paul Island Tour's cheapest package, TDX-300L, 3 days / 2 nights, $2,795 a person sharing, airfare not
  included (lodging, meals and guiding are). The row is $2,031: $2,795 less the 2 nights of lodging and meals the model already
  charges there ($239 + $143 a night), so a 2-night stay costs the package and each further night the area's rate.
- **Gambell** has no published daily rate (guided trips bundle the ATVs: WINGS $7,990). The row is an assumed $500: the $50
  land permit plus ATV hire at $150 a day for 3 days, the low end of $150-240 a day for ATV rentals elsewhere in Alaska.
