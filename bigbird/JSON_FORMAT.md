# The screens' data (`--json`)

`python -m bigbird.recommend [weekend | morning | chase] --json` prints a screen's data instead of
its text. The website (`bigbird/website/app.py`) renders exactly this data, and the terminal text is made
from it too (`bigbird/recommend.py`), with every word from `bigbird/wording/`. Each screen is one
JSON object, made by `bigbird/screens/` (`weekend`, `morning`, `chase`). This file covers the Bay Area screens; the
continental screens' data (`python -m bigbird.continental.recommend ... --json`) is made by `bigbird/continental/screens.py`.

Conventions:
- **Dates** are ISO strings, `"2025-11-10"`. A **week** is `{"first": "2025-11-12", "last": "2025-11-18"}`
  (the planner's weeks are 7-day blocks from Jan 1; the last week runs to Dec 31).
- **Chances** are numbers from 0 to 1, not rounded (the screens show them rounded to 5%).
- **Hotspot names** are exactly as eBird spells them (`"Presidio--Battery Godfrey"`); `wording.hotspot`
  turns them into display text. A list of **stops** is a list of hotspot names in driving order.
- A **next outing** is `{"week": a week, "stops": one list of stops per outing that week}`.
- **Hours** are decimal hours (`7.47`), **money** dollars (`52.35`); `null` money means no money limit.
- `null` means "not known" or "does not apply"; every key is always present unless this file says
  "only when". 
- **Outcome codes**: verdicts, reasons, warnings and messages are an object with `"code"` and that
  code's numbers. Their keys depend on the code and are listed at the end ("Outcome codes").

A test (`bigbird/tests/test_json_format.py`) fails if a screen's keys change without this file
being updated: it compares the lines "- `key`" under each screen's heading with the keys the screens
produce. A path like `outings[].targets[].chance` is the `chance` of each target of each outing.

## weekend

This week's outing(s): `python -m bigbird.recommend [weekend] --json`.

- `screen`: `"weekend"`
- `date`: the situation's date
- `week`: the planner week, 1 to 52
- `week_dates`: this week's days (a week)
- `week_dates.first`: the week's first day
- `week_dates.last`: the week's last day
- `days_left_in_week`: days left in this week, today included
- `profile`: the profile's name
- `travel_mode`: `"car"` or `"bike"`
- `outing_hours_limit`: the door-to-door hour limit of an outing, or `null` for none
- `home`: where the birder lives
- `home.latitude`: degrees
- `home.longitude`: degrees
- `money_left`: dollars left this year, or `null` with no money limit
- `year_list`: species on the year list
- `year_list_in_tables`: of those, the species in our tables (the rest did not match a name)
- `year_list_complete_up_to`: the newest sighting in the eBird file, or `year_list_updated`, or `null`
- `alerts_in_range`: alerts some affordable outing can reach
- `warnings`: stale inputs, names that did not match (outcome codes, below)
- `kind`: `"outing"` (go out this week), `"stay home"` (the plan saves the money), `"nothing"`
  (no outing finds 0.5 new birds or more), `"done"` (this week's outings are taken), `"no day"` (no outing done and no day
  left at home this week: every day left is on a trip, busy or skipped)
- `outings_per_week`: 1 or 2 (the profile: every week's default)
- `outings_this_week`: 1 or 2, this week's number of outings, those done included (the situation's `outings_this_week` when the birder chose it for this week only, else `outings_per_week`)
- `outings_done_this_week`: outings already taken this week (`done_this_week`)
- `done_this_week`: their hotspots
- `trip_days`: the days of this week's outings still to come
- `trip_days[].day`: a date
- `trip_days[].default`: `true` when the situation did not give it (the last day of the week)
- `outings`: this week's planned outings, in day order (empty with `kind` other than `"outing"`)
- `outings[].number`: the outing's number this week (1 or 2)
- `outings[].day`: its day
- `outings[].day_default`: `true` when the day is a default
- `outings[].stops`: its stops
- `outings[].places`: the stops on the map
- `outings[].places[].name`: hotspot name
- `outings[].places[].latitude`: degrees
- `outings[].places[].longitude`: degrees
- `outings[].travel_mode`: `"car"` or `"bike"`
- `outings[].hours`: door to door
- `outings[].driving_hours`: on the road (riding, by bike)
- `outings[].hours_per_stop`: birding at each stop
- `outings[].money`: its cost, or `null` with no money limit
- `outings[].estimated`: `true` when a leg has no road time (1.3 times the straight line)
- `outings[].expected_new_species`: expected new birds (for outing 2: beyond what outing 1 finds)
- `outings[].chance_of_at_least_one`: chance of at least one new bird
- `outings[].targets`: up to 7 species not on the list with a chance of 15% or more, most likely first
- `outings[].targets[].species`: common name
- `outings[].targets[].scientific_name`: scientific name, or `null`
- `outings[].targets[].chance`: the chance on this outing this week (outing 2: found here and missed on outing 1)
- `outings[].targets[].chance_by_week`: 52 chances, one per planner week, at the same stops (outing 2: beyond outing 1's stops in each week), for the season strip
- `outings[].more_targets`: every other species at 15% or more, after the first 7, with the keys of `targets` (the website's More)
- `outings[].more_targets[].species`: as `targets`
- `outings[].more_targets[].scientific_name`: as `targets`
- `outings[].more_targets[].chance`: as `targets`
- `outings[].more_targets[].chance_by_week`: as `targets`
- `outings[].expected_below_targets`: the new birds the species under 15% add together (with the targets, more targets and any alerted bird, they add up to `expected_new_species`)
- `outings[].data`: one per stop, in driving order: how many checklists the stop's chances rest on
- `outings[].data[].checklists`: checklists in the 3-week window around this week
- `outings[].data[].label`: `"GOOD"` (50 or more), `"FAIR"` (20 to 49), `"THIN"` (under 20), `"NONE"` (an alert place)
- `outings[].alerts_here`: alerted birds at its stops
- `outings[].alerts_here[].species`: common name
- `outings[].alerts_here[].chance`: the chance of finding it on this outing's day (still there that day x the chance of finding it; the same number as the alerts list and the chase card for that day)
- `outings[].hours_limit`: this outing day's hour limit (`trip_hours`; the profile's `outing_hours_limit` unless the day was made shorter, or `usual_hours` on a day not chosen when a day was made longer)
- `outings[].reason`: a "why now" or `null` (outcome code)
- `outings[].value_by_dec31`: for outing 1, the plan's expected new birds by Dec 31; `null` for outing 2
- `no_second_outing`: why a week that allows 2 outings has 1: `"saves_money"`, `"nothing_more"`, or `null`
- `also_good`: up to 2 other outings this week, with the keys of `outings` (not valued over the year)
- `also_good[].label`: `"most_birds"`, `"next_most_birds"` (finds fewer than the plan's) or `"short"` (4 hours or less)
- `also_good[].stops`: as `outings`
- `also_good[].places`: as `outings`
- `also_good[].places[].name`: as `outings`
- `also_good[].places[].latitude`: as `outings`
- `also_good[].places[].longitude`: as `outings`
- `also_good[].travel_mode`: as `outings`
- `also_good[].hours`: as `outings`
- `also_good[].driving_hours`: as `outings`
- `also_good[].hours_per_stop`: as `outings`
- `also_good[].money`: as `outings`
- `also_good[].estimated`: as `outings`
- `also_good[].expected_new_species`: as `outings`
- `also_good[].chance_of_at_least_one`: as `outings`
- `also_good[].targets`: as `outings`
- `also_good[].targets[].species`: as `outings`
- `also_good[].targets[].scientific_name`: as `outings`
- `also_good[].targets[].chance`: as `outings`
- `also_good[].targets[].chance_by_week`: as `outings`
- `also_good[].more_targets`: as `outings`
- `also_good[].more_targets[].species`: as `outings`
- `also_good[].more_targets[].scientific_name`: as `outings`
- `also_good[].more_targets[].chance`: as `outings`
- `also_good[].more_targets[].chance_by_week`: as `outings`
- `also_good[].expected_below_targets`: as `outings`
- `also_good[].data`: as `outings`
- `also_good[].data[].checklists`: as `outings`
- `also_good[].data[].label`: as `outings`
- `also_good[].alerts_here`: as `outings`
- `also_good[].alerts_here[].species`: as `outings`
- `also_good[].alerts_here[].chance`: as `outings`, on the week's first outing day
- `also_good[].day`: the week's first outing day (the day these are valued for)
- `also_good[].reason`: "why now" or "can wait" (outcome code), or `null`
- `also_good[].value_by_dec31`: always `null`
- `stay_home`: only meaningful with `kind` `"stay home"`, else `null`
- `stay_home.saved_for`: the plan's next outing (a next outing, described here key by key), or `null`
- `stay_home.saved_for.week`: its week
- `stay_home.saved_for.week.first`: a date
- `stay_home.saved_for.week.last`: a date
- `stay_home.saved_for.stops`: one list of stops per outing that week
- `stay_home.value_by_dec31`: the plan's expected new birds by Dec 31
- `stay_home.best_expected_now`: the best outing's expected new birds this week
- `stay_home.cost_now`: that outing's cost (only with a next outing, `saved_for`)
- `stay_home.expected_then`: the expected new birds of the plan's next outing(s), in the week the money is saved for (only with `saved_for`)
- `stay_home.cost_then`: their cost (only with `saved_for`)
- `stay_home.same_outing`: `true` when the next outing is the same as this week's best (only with `saved_for`)
- `nothing`: only with `kind` `"nothing"`, else `null`
- `nothing.best_outing`: the stops of this week's best affordable outing, or `null`
- `nothing.best_expected`: its expected new birds, or `null`
- `nothing.next_outing`: the plan's next outing (a next outing), or `null`
- `nothing.number_of_outings`: outings within the hour limit and range (0: none fits)
- `nothing.cheapest_trip`: the cheapest outing's cost when even that is more than the money left, else `null`
- `done`: only with `kind` `"done"`, else `null`
- `done.next_outing`: the plan's next outing (a next outing), or `null`
- `no_day`: only with `kind` `"no day"`, else `null`
- `no_day.next_outing`: the plan's next outing (a next outing), or `null`
- `alerts`: every alert not already on the year list; birds on this week's outings first
- `alerts[].species`: common name
- `alerts[].scientific_name`: scientific name, or `null`
- `alerts[].location`: the hotspot, or the place the alert names when it was given by coordinates
- `alerts[].near`: the hotspot within 1 km of that place (one trip), or `null`
- `alerts[].on_this_weeks_outing`: `true` when this week's planned outing goes there
- `alerts[].can_chase`: `true` when some affordable outing goes there
- `alerts[].last_reported`: a date
- `alerts[].day`: the day its chance is for (the day of the outing that goes there, else the week's first outing day)
- `alerts[].probability_there`: the chance it is still there that day
- `alerts[].chance`: the chance of finding it that day (still there x the chance of finding it), the one number for this bird and day everywhere
- `alerts[].first_reported`: a date
- `alerts[].spans_next_week`: `true` when its chase card's 7 days reach into next week
- `alerts[].reported_on_the_day`: `true` when it was reported on that day (then it is there)
- `alerts[].verdict`: the plan's own verdict (outcome code)
- `rest_of_year`: the plan's later weeks
- `rest_of_year[].week`: the week
- `rest_of_year[].week.first`: a date
- `rest_of_year[].week.last`: a date
- `rest_of_year[].outings`: one list of stops per outing that week
- `rest_of_year[].expected_new_species`: the new birds that week's outings add to the plan (this week's outings and these weeks add up to `expected_by_dec31`)
- `expected_this_week`: the new birds this week's outings are expected to find (the sum of `outings[].expected_new_species`)
- `expected_by_dec31`: the plan's expected new birds by Dec 31
- `money_planned`: the plan's cost for the rest of the year, or `null` with no money limit
- `out_of_reach`: hotspots no outing reaches
- `out_of_reach[].hotspot`: hotspot name
- `out_of_reach[].reason`: why, in words (for the curious; not screen text)
- `out_of_reach[].kind`: `"hours"`, `"range"`, `"area"` or `"bike route"`
- `notes`: note codes: `"sensitive_species"`, and `"estimated_times"` when some leg is estimated
- `week_boundary`: when the week ends within the next few days, else `null` (outcome code)
- `footer`: note codes: `"optimism"`, and `"road_times"` when road times came from openrouteservice

Example (Nov 10, 2025 demo, car, 2 outings a week; shortened):

```json
{"screen": "weekend", "date": "2025-11-10", "week": 45, "week_dates": {"first": "2025-11-05", "last": "2025-11-11"},
 "kind": "outing", "outings_per_week": 2, "money_left": null, "expected_by_dec31": 55.91,
 "outings": [{"number": 2, "day": "2025-11-11", "day_default": true,
              "stops": ["Pt. Reyes--Abbotts Lagoon", "Fort Mason"], "hours": 7.47, "money": null,
              "expected_new_species": 5.59, "chance_of_at_least_one": 0.9991,
              "targets": [{"species": "Red-masked Parakeet", "scientific_name": "Psittacara erythrogenys",
                           "chance": 0.618, "chance_by_week": [0.627, 0.67, 0.686, 0.707, "... 52 in all"]}],
              "data": [{"checklists": 268.0, "label": "GOOD"}, {"checklists": 296.0, "label": "GOOD"}],
              "reason": null, "value_by_dec31": null}],
 "alerts": [{"species": "Rusty Blackbird", "location": "Fort Mason", "on_this_weeks_outing": true,
             "last_reported": "2025-11-10", "day": "2025-11-11", "probability_there": 0.464,
             "verdict": {"code": "on_plan", "day": "2025-11-11", "outing": 2}}]}
```

## morning

The day-of re-plan: `python -m bigbird.recommend morning --done "A;B" --seen "X;Y" --hours-left 4.5 --json`.

- `screen`: `"morning"`
- `date`: the situation's date
- `at`: the last hotspot done (where the birder is), or `null` (not started, or at a point away from
  every hotspot: then `at_place` is that point)
- `at_place`: where the birder is, or `null` (not started). The options start here.
- `at_place.name`: hotspot name, or `null` for a point away from every hotspot (website's "Somewhere
  else"; its first leg is estimated from the distance)
- `at_place.latitude`: degrees
- `at_place.longitude`: degrees
- `home`: where the birder lives
- `home.latitude`: degrees
- `home.longitude`: degrees
- `hours_left`: until the birder must be home
- `done`: the hotspots done today
- `seen_today`: the species seen today (matched names)
- `new_today`: of those, the ones not yet on the year list
- `warnings`: names that did not match, a plan that no longer fits (outcome codes)
- `planned_outing`: the stops of today's planned outing, or `null`
- `other_outing`: with 2 outings a week, the week's other outing (it stays as planned), else `null`
- `other_outing.day`: its day
- `other_outing.stops`: its stops
- `options`: up to 3 ways to spend the rest of the day, most expected new birds first
- `options[].stops`: the next stops, in driving order from here
- `options[].places`: the stops on the map
- `options[].places[].name`: hotspot name
- `options[].places[].latitude`: degrees
- `options[].places[].longitude`: degrees
- `options[].rest_of_plan`: `true` for the rest of the planned outing
- `options[].saved_for`: when the year plan visits one of these stops later, else `null`
- `options[].saved_for.stop`: that stop
- `options[].saved_for.week`: that week
- `options[].saved_for.week.first`: a date
- `options[].saved_for.week.last`: a date
- `options[].expected_new_species`: expected new birds
- `options[].chance_of_at_least_one`: chance of at least one new bird
- `options[].per_added_hour`: expected new birds per hour more than going straight home
- `options[].added_hours`: hours more than going straight home
- `options[].hours_until_home`: from now until home
- `options[].added_money`: dollars more than going straight home, or `null` with no money limit
- `options[].alerts_here`: the alerted birds these stops reach, with their chance today (birds seen today left out)
- `options[].alerts_here[].species`: common name
- `options[].alerts_here[].chance`: the chance of seeing it today, as the weekly screen's
- `options[].targets`: as the weekly screen's targets, without `chance_by_week`
- `options[].targets[].species`: common name
- `options[].targets[].scientific_name`: scientific name, or `null`
- `options[].targets[].chance`: the chance on this option
- `options[].more_targets`: every other species at 15% or more, after the first 7, as `targets`
- `options[].more_targets[].species`: common name
- `options[].more_targets[].scientific_name`: scientific name, or `null`
- `options[].more_targets[].chance`: the chance on this option
- `options[].expected_below_targets`: the new birds the species under 15% add together
- `head_home_rate`: when no option adds `head_home_below` new birds an hour, the best rate; else `null`
- `head_home_below`: the rate under which the screen says "head home" (0.3, assumed)
- `straight_home_hours`: from where the birder is straight home, or `null` before they say where they are
- `footer`: note codes, as the weekly screen

Example (Nov 10 demo, $400, at Don Edwards NWR--Ravenswood Salt Pond SF2, 4.5 hours left; shortened):

```json
{"screen": "morning", "date": "2025-11-10", "at": "Don Edwards NWR--Ravenswood Salt Pond SF2", "hours_left": 4.5,
 "options": [{"stops": ["Hayward Regional Shoreline", "Coyote Point County Park"], "rest_of_plan": false,
              "saved_for": {"stop": "Hayward Regional Shoreline", "week": {"first": "2025-12-03", "last": "2025-12-09"}},
              "expected_new_species": 6.37, "per_added_hour": 1.56, "added_hours": 4.09, "hours_until_home": 4.45,
              "added_money": 29.9, "targets": [{"species": "Black Turnstone", "chance": 0.74}]}],
 "head_home_rate": null}
```

## chase

The chase cards: `python -m bigbird.recommend chase [--alert NAME] [--day Mon] --json`.

- `screen`: `"chase"`
- `date`: the situation's date
- `chosen_day`: the day of `--day`, or `null`
- `home`: where the birder lives
- `home.latitude`: degrees
- `home.longitude`: degrees
- `message`: instead of cards, when there is no alert (outcome code), else `null`
- `warnings`: as the weekly screen, plus `"several_alerts"`
- `week_boundary`: as the weekly screen
- `cards`: one per alert (one per place when a species was reported at several)
- `cards[].species`: common name
- `cards[].scientific_name`: scientific name, or `null`
- `cards[].location`: as `alerts[].location` on the weekly screen
- `cards[].near`: as `alerts[].near`
- `cards[].on_list`: `true` when the species is already on the year list (then the card has only these five keys)
- `cards[].today`: the situation's date
- `cards[].first_reported`: a date
- `cards[].last_reported`: a date
- `cards[].confirmed`: from the alert: `true` (reviewed), `false` (not yet reviewed), or `null` (not given)
- `cards[].checklists`: from the alert: how many checklists report it, or `null`
- `cards[].photo`: from the alert: `true`, `false`, or `null`
- `cards[].birds_per_year`: separate rare birds of the species a year at our hotspots, or `null` (never recorded as a rarity here)
- `cards[].comes_back`: `true` with more than 5 a year (the card says it may come back)
- `cards[].place`: the hotspot on the map
- `cards[].place.name`: hotspot name
- `cards[].place.latitude`: degrees
- `cards[].place.longitude`: degrees
- `cards[].day`: the day `probability_there` is for (this week's first outing day)
- `cards[].probability_there`: the chance it is still there that day
- `cards[].probability_there_a_week_later`: the chance it is still there 7 days later
- `cards[].reported_on_the_day`: `true` when it was reported on that day
- `cards[].detection`: the chance of finding it if it is there (0.7, assumed)
- `cards[].success_by_day`: the chance of seeing it on each of the 7 days from today (and the chosen day if it is the 8th)
- `cards[].success_by_day[].date`: a date
- `cards[].success_by_day[].chance`: still there that day x `detection`
- `cards[].planned_day`: the day of this week's outing that goes there, or `null`
- `cards[].judged_day`: the day the verdict is about: `chosen_day` with `--day`; without, for a bird on this week's plan, its best day of this week's remaining days (the highest chance as shown; on a tie the planned day, else the earliest); else `null`
- `cards[].case`: when a day is judged with the rules of `--day`: `"a"` (on the plan), `"b"` (extra trip, money limit), `"c"` (no money limit), or `null` (the plan's own verdict)
- `cards[].verdict`: the verdict (outcome code): for `judged_day` (with `--day`, or a planned bird's best day when it is not the planned day), else the plan's own
- `cards[].travel`: the outing that would chase it this week, or `null` when none can
- `cards[].travel.stops`: its stops (this week's planned outing when `planned`)
- `cards[].travel.planned`: `true` when it is this week's planned outing
- `cards[].travel.hours`: door to door
- `cards[].travel.money`: its cost, or `null`
- `cards[].travel.one_way_hours`: home to the bird's hotspot
- `cards[].travel.mode`: `"car"` or `"bike"`
- `cards[].travel.estimated`: `true` when that leg has no road time
- `footer`: note codes (`"road_times"` when road times came from openrouteservice)

Example (Nov 10 demo, car, 2 outings a week, `--alert "Rusty Blackbird" --day Mon`; shortened):

```json
{"screen": "chase", "date": "2025-11-10", "chosen_day": "2025-11-10",
 "cards": [{"species": "Rusty Blackbird", "location": "Fort Mason", "first_reported": "2025-11-10",
            "last_reported": "2025-11-10", "birds_per_year": 0.9, "comes_back": false, "detection": 0.7,
            "success_by_day": [{"date": "2025-11-10", "chance": 0.7}, {"date": "2025-11-11", "chance": 0.325}],
            "planned_day": "2025-11-11", "case": "a",
            "verdict": {"code": "swap_days", "bird_outing": 2, "other_outing": 1, "chosen_day": "2025-11-10",
                        "planned_day": "2025-11-11", "net_change": 0.2,
                        "changes": [{"species": "Rusty Blackbird", "before": 0.325, "after": 0.7},
                                    {"species": "Bar-tailed Godwit", "before": 0.7, "after": 0.579},
                                    {"species": "Least Bittern", "before": 0.7, "after": 0.578}]},
            "travel": {"stops": ["Pt. Reyes--Abbotts Lagoon", "Fort Mason"], "planned": true, "hours": 7.47,
                       "money": null, "one_way_hours": 0.92, "mode": "car", "estimated": false}}]}
```

## Outcome codes

Each is an object with `"code"` and the keys listed (`bigbird/wording/` has one template per code).

Chase verdicts (`alerts[].verdict`, `cards[].verdict`):
- `go_on_day`: `chosen_day`, `chance_chosen`, `planned_day`, `chance_planned` (the bird is on a planned outing; the chosen day is at least 10 points better)
- `swap_days`: `bird_outing`, `other_outing`, `chosen_day`, `planned_day`, `net_change`, `changes` (a list of `species`, `before`, `after`, this bird first)
- `keep_plan`: `reason` (`"not_better"`, `"swap_does_not_pay"` or `"same_day"`), `planned_day`, `chance_planned`, `chosen_day`, `chance_chosen`, and with `"swap_does_not_pay"` also `net_change`, `changes`
- `extra_trip`, `no_extra_trip`: `chosen_day`, `gain`, `bird_expected`, `others_expected`, `loss`, `cost`, `margin` (new birds by Dec 31: gain = bird_expected + others_expected - loss; worth it above `margin`, 0.5)
- `your_time`: `chosen_day`, `chance_chosen`, `trip_hours`, `birds_per_year`, `comes_back` (no money limit: no verdict)
- `on_plan`: `day`, `outing` (the outing's number with 2 outings a week, else `null`)
- `saves_money`: `saved_for` (a week), `cost` (of the outing that would chase it), `expected_then` (the plan's expected new birds in the week saved for), `visit` (the week the plan goes there, or `null`), and with a visit `still_there`
- `later_visit`: `visit`, `still_there` (the chance it is still there then)
- `not_in_plan`, `out_of_reach`, `cannot_afford`: no other keys

Reasons (`outings[].reason`, `also_good[].reason`):
- `why_now`: `species`, `chance_now`, `later_best` (its best chance on any outing later this year)
- `can_wait`: `hotspot`, `week` (the plan goes to that stop then)

Warnings (`warnings[]`):
- `year_list_old`: `days`, `newest` (a date)
- `tables_old`: `months`, `last_year`
- `species_not_matched`, `hotspots_not_matched`, `alert_species_unknown`: `names` (a list of `typed`, `suggestions`)
- `not_one_species`: `names` (strings, e.g. `"gull sp."`)
- `alert_species_in_tables`: `species`
- `alert_species_elsewhere`: `species` (an alert species the caller knows, in `species_elsewhere`, that these tables lack)
- `money_not_used`: `dollars`
- `rest_no_longer_fits`: `hours`
- `several_alerts`: `count`, `species`

Messages (`message`):
- `no_alerts`: no other keys
- `no_alert_for`: `names` (a list of `typed`, `suggestions`)

Week boundary (`week_boundary`):
- `week_boundary`: `week`, `last_day`, `next_day` (no `code`: there is one kind)
