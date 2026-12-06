#!/usr/bin/env python3
"""List the datasets ingested into an Insarmaps host, largest first, with their disk use (point table in the
database plus recolor store) and a command to remove each; or remove datasets (--remove)."""
import argparse
import json
import os
import shlex
import subprocess
import sys

from minsar.insarmaps_utils.insarmaps_step2 import INSARMAPS_DB_PASSWORD_FILE, ingest_step2_rsh, insarmaps_host_is_local

EPILOG = """Examples:
  get_insarmaps_listing.py
  get_insarmaps_listing.py --host $INSARMAPSHOST
  get_insarmaps_listing.py --sort project
  get_insarmaps_listing.py --remove S1_IW12_048_0081_0082_20190103_20211229_N25850W080520_S00000W000000
"""

# Runs on the Insarmaps host (python3 -, in its minsar environment): prints one JSON line after the marker.
PROBE = r'''
import json, os, shutil, subprocess
import psycopg2

MARKER = "###LISTING_JSON###"
password = "".join(subprocess.check_output(["sudo", "-n", "cat", PASSWORD_FILE], text=True).split())
store_root = os.environ.get("INSARMAPS_RECOLOR_STORE_DIR") or "/data/insarmaps2/recolor_store"

def tree_bytes(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
            except OSError:
                pass
    return total

con = psycopg2.connect(dbname="pgis", user="insaradmin", password=password, host="127.0.0.1")
cur = con.cursor()
cur.execute("""
SELECT a.id, a.unavco_name, a.project_name, a.stringdates[1], a.stringdates[array_length(a.stringdates, 1)],
       array_length(a.stringdates, 1), COALESCE(pg_total_relation_size(c.oid), 0), COALESCE(c.reltuples, 0)::bigint
FROM area a
LEFT JOIN pg_class c ON c.relname = a.id::text AND c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
""")
datasets = []
for area_id, name, project, first, last, ndates, db_bytes, points in cur.fetchall():
    datasets.append({"id": area_id, "name": name, "project": project, "first": first, "last": last,
                     "ndates": ndates or 0, "db_bytes": db_bytes, "points": max(points, 0),
                     "store_bytes": tree_bytes(os.path.join(store_root, str(area_id)))})
disks = {}
for label, path in (("recolor store", store_root),):
    if os.path.isdir(path):
        disks[label] = dict(zip(("path", "total", "used", "free"), (path,) + tuple(shutil.disk_usage(path))))
try:
    cur.execute("SHOW data_directory")
    pg_dir = cur.fetchone()[0]
    disks["database"] = dict(zip(("path", "total", "used", "free"), (pg_dir,) + tuple(shutil.disk_usage(pg_dir))))
except Exception:
    con.rollback()
cur.execute("SELECT pg_database_size(current_database())")
db_total = cur.fetchone()[0]
con.close()
print(MARKER + json.dumps({"datasets": datasets, "disks": disks, "db_total": db_total, "store_root": store_root}))
'''
MARKER = "###LISTING_JSON###"


def create_parser():
    """Command-line parser."""
    parser = argparse.ArgumentParser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default=os.environ.get("INSARMAPSHOST2"), help="Insarmaps host (default: $INSARMAPSHOST2)")
    parser.add_argument("--sort", choices=["size", "project", "name", "date"], default="size", help="listing order (default: %(default)s)")
    parser.add_argument("--remove", nargs="+", metavar="DATASET", help="remove these datasets (their unavco_name) from the host")
    return parser


def remote_minsar_command(host, body, stdin_text=None, capture=False):
    """Run a bash body in the minsar environment of the Insarmaps host (here when the host is this machine)."""
    remote_minsar_home = os.environ.get("INSARMAPS_REMOTE_MINSAR_HOME") or "/data/insarmaps2/code/minsar"
    if insarmaps_host_is_local(host):
        argv = ["bash", "-c", body]
    else:
        remote_user = (os.environ.get("REMOTEUSER") or "exouser").strip() or "exouser"
        full = (f"export MINSAR_HOME={shlex.quote(remote_minsar_home)}; "
                f'source "$MINSAR_HOME/setup/environment.bash" >/dev/null 2>&1; {body}')
        argv = shlex.split(ingest_step2_rsh()) + [f"{remote_user}@{host}", "bash -lc " + shlex.quote(full)]
    # argv from the operator's own ssh settings; every value in body went through shlex.quote
    return subprocess.run(argv, input=stdin_text, text=True, capture_output=capture)  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit, python.lang.security.audit.dangerous-subprocess-use-tainted-env-args


def fetch_listing(host):
    """Query the host's database and recolor store; return the probe's dict."""
    probe = f"PASSWORD_FILE = {INSARMAPS_DB_PASSWORD_FILE!r}\n" + PROBE
    result = remote_minsar_command(host, "python3 -", stdin_text=probe, capture=True)
    for line in result.stdout.splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    sys.stderr.write(result.stderr)
    raise SystemExit(f"Error: no listing from {host} (exit code {result.returncode})")


def human(nbytes):
    """Bytes as a short size string."""
    size = float(nbytes)
    for unit in ("B", "K", "M", "G", "T"):
        if size < 1024 or unit == "T":
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024


def print_listing(host, listing, sort_key):
    """Print the datasets table, disk summary and remove commands."""
    datasets = listing["datasets"]
    for d in datasets:
        d["total"] = d["db_bytes"] + d["store_bytes"]
        d["project"] = d["project"] or ""
    orders = {"size": lambda d: -d["total"], "project": lambda d: (d["project"], d["name"]),
              "name": lambda d: d["name"], "date": lambda d: (d["last"] or "", d["name"])}
    datasets.sort(key=orders[sort_key])

    print(f"Insarmaps host: {host}   datasets: {len(datasets)}   recolor store: {listing['store_root']}")
    for label, disk in listing["disks"].items():
        pct = 100 * disk["used"] / disk["total"] if disk["total"] else 0
        print(f"  {label:14s} {disk['path']}: used {human(disk['used'])} of {human(disk['total'])} ({pct:.0f}%), free {human(disk['free'])}")
    print(f"  database size: {human(listing['db_total'])}   datasets total: {human(sum(d['total'] for d in datasets))}")
    print()

    proj_width = max([len("project")] + [len(d["project"]) for d in datasets])
    print(f"{'#':>3} {'total':>7} {'db':>7} {'store':>7} {'points':>10} {'dates':>5}  {'first':8} {'last':8}  {'project':{proj_width}}  dataset")
    for i, d in enumerate(datasets, 1):
        print(f"{i:>3} {human(d['total']):>7} {human(d['db_bytes']):>7} {human(d['store_bytes']):>7} {d['points']:>10} "
              f"{d['ndates']:>5}  {(d['first'] or '-'):8} {(d['last'] or '-'):8}  {d['project']:{proj_width}}  {d['name']}")
    print()
    print("Remove commands:")
    for d in datasets:
        print(f"get_insarmaps_listing.py --host {host} --remove {d['name']}")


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
    """Remove each dataset (table, rows, recolor store) with json_mbtiles2insarmaps.py --remove on the host."""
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
    if args.remove:
        remove_datasets(args.host, args.remove)
        return
    print_listing(args.host, fetch_listing(args.host), args.sort)


if __name__ == "__main__":
    main()
