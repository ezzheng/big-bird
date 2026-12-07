#!/bin/bash
# Creates the staff site's server, copies the code and the data to it, and starts the site (deploy/README.md).
# Run it locally from the repository:
#     PROJECT=... PASSWORD=... END=2026-12-16T17:00:00Z bash deploy/launch.sh
# The server deletes itself and its disk at END (Compute Engine's termination time), so it can't run up a bill after that.
set -euo pipefail
ZONE="${ZONE:-us-west1-b}"; NAME="${NAME:-bigbird-staff}"
DATA="${DATA:-data}"                    # the data folder holding the year model
: "${PROJECT:?set PROJECT, your Google Cloud project id}"; : "${PASSWORD:?set PASSWORD}"; : "${END:?set END, e.g. 2026-12-16T17:00:00Z}"
G="gcloud --project $PROJECT"

$G services enable compute.googleapis.com
until $G compute zones describe "$ZONE" > /dev/null 2>&1; do sleep 15; done     # a newly enabled API takes minutes to reach everywhere
$G compute firewall-rules describe bigbird-web > /dev/null 2>&1 || \
  $G compute firewall-rules create bigbird-web --allow tcp:80,tcp:443 --target-tags bigbird-web --description "Big Bird staff site"
$G compute instances create "$NAME" --zone "$ZONE" --machine-type e2-standard-2 \
  --image-family debian-12 --image-project debian-cloud --boot-disk-size 30GB --boot-disk-type pd-balanced \
  --tags bigbird-web --termination-time "$END" --instance-termination-action DELETE
IP=$($G compute instances describe "$NAME" --zone "$ZONE" --format 'get(networkInterfaces[0].accessConfigs[0].natIP)')
HOST="${IP//./-}.sslip.io"
SSH="$G compute ssh $NAME --zone $ZONE --command"
until $SSH true 2> /dev/null; do sleep 5; done
$SSH "sudo mkdir -p /srv/bigbird/data/demo /srv/bigbird/data/travel && sudo chown -R \$USER /srv/bigbird"

# The code: this commit's tracked files.
git archive HEAD | $SSH "tar -x -C /srv/bigbird"
# The data: the year model, the Bay Area tables, the home areas and the demo's kept plans. The outing caches are made again
# on the server, and only the demo home's road times go (deploy/demo_travel.py). The pax format keeps the files' exact
# modification times, which the year model checks before it trusts its packages (bigbird/continental/model.py).
tar --format pax -c -C "$DATA" --exclude 'outing_list_cache_*' --exclude 'areas/*/travel' \
  continental/aba_2016_2025 tables/bay_area_2016_2025 areas demo/plans | $SSH "tar -x -C /srv/bigbird/data"
TRAVEL=$(mktemp -d); .venv/bin/python -m deploy.demo_travel "$TRAVEL" 2> /dev/null || python -m deploy.demo_travel "$TRAVEL"
tar -c -C "$TRAVEL" . | $SSH "tar -x -C /srv/bigbird/data/travel"; rm -r "$TRAVEL"

$SSH "sudo bash /srv/bigbird/deploy/server_setup.sh $HOST '$PASSWORD'"
echo "The staff link: https://$HOST/demo?key=$PASSWORD (it deletes itself at $END)."
