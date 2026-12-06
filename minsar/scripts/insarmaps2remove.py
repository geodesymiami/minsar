#!/usr/bin/env python3
"""Remove datasets from an Insarmaps host (point table, rows, recolor store) with json_mbtiles2insarmaps.py --remove,
run on the host. Dataset names (unavco_name) are listed by get_insarmaps_listing.py."""
import argparse
import os
import shlex
import sys

from minsar.insarmaps_utils.insarmaps_step2 import INSARMAPS_DB_PASSWORD_FILE
from minsar.scripts.get_insarmaps_listing import remote_minsar_command

EPILOG = """Examples:
  insarmaps2remove.py S1_IW12_048_0081_0082_20190103_20211229_N25850W080520_S00000W000000
  insarmaps2remove.py --host $INSARMAPSHOST S1_IW12_048_0081_0082_20190103_20211229_N25850W080520_S00000W000000
"""


def create_parser():
    """Command-line parser."""
    parser = argparse.ArgumentParser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("datasets", nargs="+", metavar="DATASET", help="dataset names (unavco_name) to remove")
    parser.add_argument("--host", default=os.environ.get("INSARMAPSHOST2"), help="Insarmaps host (default: $INSARMAPSHOST2)")
    return parser


def web_credentials():
    """Insarmaps web user and password from $SSARAHOME/password_config.py."""
    ssara_home = os.environ.get("SSARAHOME", "")
    sys.path.insert(0, ssara_home)
    try:
        import password_config
        return password_config.docker_insaruser, password_config.docker_insarpass
    except (ImportError, AttributeError) as exc:
        raise SystemExit(f"Error: no docker_insaruser/docker_insarpass in $SSARAHOME/password_config.py ({ssara_home}): {exc}")


def remove_datasets(host, names):
    """Remove each dataset with json_mbtiles2insarmaps.py --remove on the host; exit 1 if any removal failed."""
    web_user, web_pass = web_credentials()
    failed = []
    for name in names:
        body = (f"pg_pass=$(sudo -n cat {shlex.quote(INSARMAPS_DB_PASSWORD_FILE)} | tr -d '[:space:]') && "
                f'json_mbtiles2insarmaps.py --remove {shlex.quote(name)} -u insaradmin -p "$pg_pass" --host 127.0.0.1 '
                f"-U {shlex.quote(web_user)} -P {shlex.quote(web_pass)}")
        print(f"Running.... json_mbtiles2insarmaps.py --remove {name} -u insaradmin -p *** --host 127.0.0.1 -U *** -P ***  (on {host})")
        if remote_minsar_command(host, body).returncode != 0:
            failed.append(name)
    if failed:
        raise SystemExit("Error: removal failed for: " + " ".join(failed))


def main(iargs=None):
    """Entry point."""
    args = create_parser().parse_args(iargs)
    if not args.host:
        raise SystemExit("Error: no host: set INSARMAPSHOST2 or use --host")
    remove_datasets(args.host, args.datasets)


if __name__ == "__main__":
    main()
