# The staff site

The Big Bird demo on a Google Cloud server, for the CS 238 staff. It is the same website as
`python -m bigbird.website.demo`; `staff_site.py` adds:

- **A key link**, `https://<server>/demo?key=<the key>`. The site opens only from it, and a browser that has opened it
  stays in for 30 days. Without it, a page says the demo opens from the staff's link.
- **A demo birder for each visitor.** What one visitor saves, books or skips is theirs alone, and *Start over* resets it.
- **The demo's moments** at `/demo` (January, the week of a trip, on a trip, a Seattle home), with a thin bar on every page
  naming the moment and linking back.

Year plans run one at a time across all visitors and take about 10-30 s each.

## What goes to the server

- The code: the current commit's tracked files (`git archive`).
- The year model `data/continental/aba_2016_2025` (13 GB), the Bay Area tables, the home areas' tables, and the demo's
  saved plans.
- Not `data/my_setup.json`, the outing caches, the raw eBird data, or the road times of any home but the demo's
  (`demo_travel.py` removes the others).

The tables stay on the server behind the key link and are never offered for download, as eBird's terms ask.

## Start it

From the repository, with the Google Cloud CLI installed:

```
gcloud auth login                       # once
PROJECT=<your project id> PASSWORD='<the key>' END=2026-12-13T17:00:00Z DATA=data bash deploy/launch.sh
```

`launch.sh` prints the staff link, `https://<ip-with-dashes>.sslip.io/demo?key=<the key>`. On its first start the site
plans the demo's moments again if their saved plans are out of date, which takes a few minutes. To follow its log:

```
gcloud compute ssh bigbird-staff --project <your project id> --zone us-west1-b --command "journalctl -u bigbird-staff -f"
```

## Cost and shutdown

- An e2-standard-2 (2 vCPUs, 8 GB) in us-west1 with a 30 GB disk and an external address costs about $1.85 a day. The
  site uses about 3 GB of memory.
- The server **deletes itself and its disk at END** (Compute Engine's termination time), so nothing keeps charging after
  that.
- To stop it sooner: `gcloud compute instances delete bigbird-staff --project <your project id> --zone us-west1-b`.
- Afterwards, delete the firewall rule too (it costs nothing):
  `gcloud compute firewall-rules delete bigbird-web --project <your project id>`.
