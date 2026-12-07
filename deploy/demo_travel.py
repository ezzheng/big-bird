"""Copy the saved road-time matrices for the staff site, keeping only the demo birder's home.

The matrices in ``data/travel`` (saved by ``bigbird.inputs.save_travel_matrix``) hold every home ever fetched; this copy
drops all but the demo's, so no other home goes to the server (deploy/README.md).

Usage::

    python -m deploy.demo_travel OUT_FOLDER
"""

import json
import os
import sys

import numpy

from bigbird.inputs import DEFAULT_TRAVEL_FOLDER
from bigbird.website.demo import TEMPLATE


def demo_home_key(template=TEMPLATE):
    with open(template) as f:
        profile = json.load(f)["profile"]
    return "home:{:.2f},{:.2f}".format(profile["home_latitude"], profile["home_longitude"])


def only_home(arrays_file, info_file, keep, out_folder):
    with open(info_file) as f:
        info = json.load(f)
    drop = [number for number, name in enumerate(info["location_ids"]) if name.startswith("home:") and name != keep]
    kept = [number for number in range(len(info["location_ids"])) if number not in drop]
    info = dict(
        info,
        location_ids=[info["location_ids"][n] for n in kept],
        points=[info["points"][n] for n in kept],
        homes={name: value for name, value in info["homes"].items() if name == keep},
        homes_added_order=[name for name in info.get("homes_added_order", []) if name == keep],
    )
    arrays = numpy.load(arrays_file)
    matrices = {name: arrays[name][numpy.ix_(kept, kept)] for name in arrays.files}
    os.makedirs(out_folder, exist_ok=True)
    numpy.savez(os.path.join(out_folder, os.path.basename(arrays_file)), **matrices)
    with open(os.path.join(out_folder, os.path.basename(info_file)), "w") as f:
        json.dump(info, f)
    return len(drop)


def main(arguments=None):
    out = (arguments or sys.argv[1:])[0]
    keep = demo_home_key()
    for name in sorted(os.listdir(DEFAULT_TRAVEL_FOLDER)):
        if name.endswith(".npz"):
            base = os.path.join(DEFAULT_TRAVEL_FOLDER, name[:-4])
            dropped = only_home(base + ".npz", base + ".json", keep, out)
            print("{}: kept the demo home, left out {} other home(s)".format(name[:-4], dropped))


if __name__ == "__main__":
    main()
