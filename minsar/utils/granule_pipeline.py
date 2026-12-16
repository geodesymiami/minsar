#!/usr/bin/env python3
"""
Per-granule download -> verify -> post-download command (e.g. unpack), restartable.

The state of a granule is read from the file system, never from a status file:

    <dir>/ARCHIVED_FILES/X.zip   downloaded and post-processed      -> skip
    <dir>/X.zip                  download complete                  -> post-download command only
    <dir>/X.zip.part             download interrupted               -> resume at its current size
    nothing                      not started                        -> download

A download is written to X.zip.part and renamed to X.zip only once its size matches the
catalog and the zip opens, so a file named X.zip is always complete.

Timing is written to <dir>/download_timing.txt (one line per granule: download and unpack
seconds; a block per run) and, while a download runs, to <dir>/X.download.log (one line per
PROGRESS_INTERVAL seconds; removed once the download is complete, kept if it failed).
"""

import datetime
import os
import shlex
import signal
import socket
import subprocess
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

TIMING_FILE = 'download_timing.txt'
ARCHIVE_DIR = 'ARCHIVED_FILES'
PROGRESS_INTERVAL = 60        # seconds between lines in X.download.log
CHUNK_SIZE = 1024 * 1024
MAX_ATTEMPTS = 3
DEFAULT_PARALLEL_UNPACK = 8   # unpacking is limited by the disk: more at once is not faster
# download_timing.txt columns after the granule name: (header, width); note is free text and comes last
TIMING_COLUMNS = [('status', 11), ('download_s', 10), ('GB', 6), ('MB/s', 6), ('unpack_s', 8), ('tries', 5)]
MB = 1024 * 1024
GB = 1024 * MB


class Interrupted(Exception):
    """Raised inside a worker when the run was asked to stop (SIGTERM / SIGINT)."""


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def product_name_url_bytes(product):
    """Return (file name, url, expected size in bytes or None) for an asf_search product."""
    props = getattr(product, 'properties', None) or {}
    url = props.get('url')
    name = props.get('fileName') or os.path.basename(urlparse(url).path)
    size = props.get('bytes')
    if isinstance(size, dict):
        entry = size.get(name)
        size = entry.get('bytes') if isinstance(entry, dict) else entry
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = None
    return name, url, size if size and size > 0 else None


def is_valid_zip(path, name=None):
    """True if name (default: path) is not a zip file name, or path opens as a zip (central directory present)."""
    if not (name or path).lower().endswith('.zip'):
        return True
    try:
        with zipfile.ZipFile(path):
            return True
    except (zipfile.BadZipFile, OSError):
        return False


def classify(directory, name, expected_bytes):
    """
    Return (state, bytes_on_disk); state is 'done', 'post', 'resume' or 'download'.

    A file X.zip that is incomplete (left by a downloader that writes to the final name)
    is renamed to X.zip.part so that it is resumed instead of downloaded again.
    """
    final = os.path.join(directory, name)
    part = final + '.part'

    if os.path.isfile(os.path.join(directory, ARCHIVE_DIR, name)):
        return 'done', 0

    if os.path.isfile(final):
        size = os.path.getsize(final)
        size_ok = expected_bytes is None or size == expected_bytes
        if size_ok and is_valid_zip(final):
            if os.path.isfile(part):
                os.remove(part)
            return 'post', size
        too_big = expected_bytes is not None and size >= expected_bytes
        if too_big or os.path.isfile(part):
            os.remove(final)
        else:
            os.replace(final, part)

    if os.path.isfile(part):
        size = os.path.getsize(part)
        if expected_bytes is not None and size > expected_bytes:
            os.remove(part)
            return 'download', 0
        return ('resume', size) if size > 0 else ('download', 0)

    return 'download', 0


def _timing_line(name, status, values, note, width):
    cells = [f'{name:<{width}}', f'{status:<{TIMING_COLUMNS[0][1]}}']
    cells += [f'{value:>{w}}' for value, (_, w) in zip(values, TIMING_COLUMNS[1:])]
    return '  '.join(cells + [note]).rstrip()


def format_timing_block(rows, header):
    """Text of one run: the header line, the column names and one line per granule.

    rows are the dicts passed to TimingLog.write (one per download attempt or unpack).
    download_s, GB and MB/s are totals over the download attempts; unpack_s is '-' until the unpack ended.
    status: ok (downloaded and unpacked), downloaded, failed, interrupted.
    """
    granules = {}
    for row in rows:
        granules.setdefault(row['granule'], []).append(row)
    names = {granule: granule[:-4] if granule.endswith('.zip') else granule for granule in granules}
    width = max([len('granule')] + [len(name) for name in names.values()])
    lines = [header, _timing_line('granule', 'status', [title for title, _ in TIMING_COLUMNS[1:]], 'note', width)]
    for granule, granule_rows in granules.items():
        downloads = [r for r in granule_rows if r['step'] == 'download']
        unpacks = [r for r in granule_rows if r['step'] == 'unpack']
        notes = []
        values = ['-', '-', '-', '-', '-']
        status = '-'
        if downloads:
            seconds = sum(float(r.get('seconds') or 0) for r in downloads)
            received = sum(int(r.get('bytes_this_attempt') or 0) for r in downloads)
            values[0] = f'{seconds:.0f}'
            values[1] = f'{received / GB:.1f}'
            values[2] = f'{received / MB / seconds:.1f}' if seconds > 0 else '-'
            values[4] = str(len(downloads))
            resumed = int(downloads[0].get('resumed_from_byte') or 0)
            if resumed > 0:
                notes.append(f'resumed at {resumed / GB:.1f} GB')
            for r in downloads:
                if r.get('message'):
                    notes.append(f"try {r.get('attempt')}: {r['message']}" if len(downloads) > 1 else r['message'])
            status = 'downloaded' if downloads[-1]['status'] == 'ok' else downloads[-1]['status']
        if unpacks:
            values[3] = f"{float(unpacks[-1].get('seconds') or 0):.0f}"
            status = unpacks[-1]['status']
            if unpacks[-1].get('message'):
                notes.append(unpacks[-1]['message'])
        lines.append(_timing_line(names[granule], status, values, '; '.join(notes), width))
    return ''.join(f'{line}\n' for line in lines)


class TimingLog:
    """Writes <dir>/download_timing.txt; safe to use from several threads.

    The file has one block per run. Blocks of earlier runs are kept; the block of this run is written
    again each time a download attempt or an unpack ends, so each granule stays on one line.
    """

    def __init__(self, directory):
        self.path = os.path.join(directory, TIMING_FILE)
        self.lock = threading.Lock()
        self.rows = []
        job_id = os.environ.get('SLURM_JOB_ID', '')
        node = socket.gethostname().split('.')[0]
        self.header = f"# {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}  " + (f'job {job_id}  ' if job_id else '') + f'node {node}'
        self.earlier_runs = ''
        if os.path.isfile(self.path) and os.path.getsize(self.path) > 0:
            with open(self.path) as f:
                self.earlier_runs = f.read().rstrip('\n') + '\n\n'

    def write(self, **row):
        with self.lock:
            self.rows.append(row)
            tmp = self.path + '.tmp'
            with open(tmp, 'w') as f:
                f.write(self.earlier_runs + format_timing_block(self.rows, self.header))
            os.replace(tmp, self.path)


def _open_stream(session, url, offset):
    headers = {'Range': f'bytes={offset}-'} if offset > 0 else {}
    kwargs = {'stream': True, 'headers': headers, 'timeout': (60, 300)}
    try:
        from asf_search.download.download import strip_auth_if_aws
        kwargs['hooks'] = {'response': strip_auth_if_aws}
    except Exception:
        pass
    return session.get(url, **kwargs)


def download_once(session, url, directory, name, expected_bytes, stop_event, timing, attempt):
    """
    One download attempt into X.part, resuming at its current size.
    Returns True when X is complete and in place; False if the attempt has to be repeated.
    """
    final = os.path.join(directory, name)
    part = final + '.part'
    progress_log = os.path.join(directory, os.path.splitext(name)[0] + '.download.log')

    offset = os.path.getsize(part) if os.path.isfile(part) else 0
    row = dict(granule=name, step='download', attempt=attempt, start=_now(), resumed_from_byte=offset,
               bytes_this_attempt=0, status='failed', message='')
    t0 = time.time()
    received = 0
    response = None

    def finish(status, message=''):
        seconds = time.time() - t0
        row.update(status=status, end=_now(), seconds=f'{seconds:.1f}', bytes_this_attempt=received,
                   mean_MB_per_s=f'{received / MB / seconds:.2f}' if seconds > 0 else '', message=message)
        timing.write(**row)

    try:
        if not (expected_bytes is not None and offset == expected_bytes):
            response = _open_stream(session, url, offset)
            row['seconds_to_first_byte'] = f'{time.time() - t0:.1f}'
            row['http_status'] = response.status_code
            row['final_host'] = urlparse(response.url).netloc

            if response.status_code == 416:
                # range not satisfiable: the .part is not a prefix of the file on the server
                response.close()
                os.remove(part)
                finish('failed', 'HTTP 416, restarting file from zero')
                return False
            if response.status_code == 200:
                if offset > 0:
                    row['message'] = 'server ignored Range, restarted from zero'
                offset = 0
                row['resumed_from_byte'] = 0
                mode = 'wb'
            elif response.status_code == 206:
                mode = 'ab'
            else:
                response.raise_for_status()
                raise RuntimeError(f'unexpected HTTP status {response.status_code}')

            last_time, last_bytes = t0, 0
            with open(part, mode) as f, open(progress_log, 'a') as plog:
                plog.write(f'# {_now()} attempt {attempt} start at byte {offset} of {expected_bytes} host {row["final_host"]}\n')
                plog.flush()
                for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                    if stop_event.is_set():
                        raise Interrupted()
                    f.write(chunk)
                    received += len(chunk)
                    now = time.time()
                    if now - last_time >= PROGRESS_INTERVAL:
                        rate = (received - last_bytes) / MB / (now - last_time)
                        plog.write(f'{_now()} {offset + received} {rate:.2f}\n')
                        plog.flush()
                        last_time, last_bytes = now, received
                now = time.time()
                rate = (received - last_bytes) / MB / (now - last_time) if now > last_time else 0
                plog.write(f'{_now()} {offset + received} {rate:.2f}\n')

        size = os.path.getsize(part)
        if expected_bytes is not None and size < expected_bytes:
            finish('failed', f'connection closed at {size} of {expected_bytes} bytes')
            return False
        if (expected_bytes is not None and size > expected_bytes) or not is_valid_zip(part, name):
            os.remove(part)
            finish('failed', f'bad file ({size} bytes, expected {expected_bytes}), removed')
            return False
        os.replace(part, final)
        # download_timing.txt has the summary; the progress log only matters while running or after a failure
        if os.path.isfile(progress_log):
            os.remove(progress_log)
        finish('ok', row['message'])
        return True
    except Interrupted:
        finish('interrupted')
        raise
    except Exception as e:
        finish('failed', f'{type(e).__name__}: {e}'[:300])
        return False
    finally:
        if response is not None:
            response.close()


def run_post_command(post_cmd, directory, name, stop_event, timing):
    """Run the post-download command for one completed file. Returns True on success."""
    final = os.path.join(directory, name)
    log_file = os.path.join(directory, os.path.splitext(name)[0] + '.unpack.log')
    quoted = shlex.quote(os.path.abspath(final))
    cmd = post_cmd.replace('{}', quoted) if '{}' in post_cmd else f'{post_cmd} {quoted}'
    row = dict(granule=name, step='unpack', attempt=1, start=_now())
    t0 = time.time()
    with open(log_file, 'a') as log:
        log.write(f'# {_now()} {cmd}\n')
        log.flush()
        proc = subprocess.Popen(cmd, shell=True, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        while proc.poll() is None:
            if stop_event.wait(1):
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                proc.wait()
                timing.write(**row, status='interrupted', end=_now(), seconds=f'{time.time() - t0:.1f}')
                raise Interrupted()
    ok = proc.returncode == 0
    timing.write(**row, status='ok' if ok else 'failed', end=_now(), seconds=f'{time.time() - t0:.1f}',
                 message='' if ok else f'exit code {proc.returncode}, see {os.path.basename(log_file)}')
    return ok


def download_granule(product, directory, session_factory, stop_event, timing):
    """Download one granule. Returns 'done', 'post' (complete, not unpacked), 'failed' or 'interrupted'."""
    name, url, expected = product_name_url_bytes(product)
    try:
        state, _ = classify(directory, name, expected)
        if state in ('done', 'post'):
            return state
        session = session_factory()
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if stop_event.is_set():
                raise Interrupted()
            if download_once(session, url, directory, name, expected, stop_event, timing, attempt):
                print(f'{_now()} downloaded: {name}', flush=True)
                return 'post'
            if stop_event.wait(10):
                raise Interrupted()
        print(f'FAILED download: {name}', flush=True)
        return 'failed'
    except Interrupted:
        return 'interrupted'
    except Exception as e:
        print(f'FAILED {name}: {type(e).__name__}: {e}', flush=True)
        return 'failed'


def unpack_granule(product, directory, post_cmd, stop_event, timing):
    """Run post_cmd on one downloaded granule. Returns 'done', 'failed' or 'interrupted'."""
    name = product_name_url_bytes(product)[0]
    try:
        if stop_event.is_set():
            raise Interrupted()
        if not run_post_command(post_cmd, directory, name, stop_event, timing):
            print(f'FAILED post-download command: {name}', flush=True)
            return 'failed'
        print(f'{_now()} unpacked: {name}', flush=True)
        return 'done'
    except Interrupted:
        return 'interrupted'
    except Exception as e:
        print(f'FAILED {name}: {type(e).__name__}: {e}', flush=True)
        return 'failed'


def _print_plan(products, directory):
    counts = {'done': 0, 'post': 0, 'resume': 0, 'download': 0}
    for product in products:
        name, _, expected = product_name_url_bytes(product)
        state, size = classify(directory, name, expected)
        counts[state] += 1
        detail = ''
        if state == 'resume':
            total = f'{expected / GB:.1f}' if expected else '?'
            detail = f' at {size / GB:.1f}/{total} GB'
        elif expected:
            detail = f' ({expected / GB:.1f} GB)'
        label = {'done': 'done', 'post': 'to unpack', 'resume': 'to resume', 'download': 'to download'}[state]
        print(f'  {name}: {label}{detail}')
    print(f"{counts['done']} done, {counts['post']} to unpack, {counts['resume']} to resume, "
          f"{counts['download']} to download", flush=True)


def _print_summary(products, results, timing):
    print('\nSummary of this run (seconds):')
    print(f"  {'granule':<45} {'result':<12} {'download':>9} {'MB/s':>7} {'unpack':>8}")
    for product, result in zip(products, results):
        name = product_name_url_bytes(product)[0]
        rows = [r for r in timing.rows if r['granule'] == name]
        dl = [r for r in rows if r['step'] == 'download']
        dl_sec = sum(float(r.get('seconds') or 0) for r in dl)
        dl_bytes = sum(int(r.get('bytes_this_attempt') or 0) for r in dl)
        rate = f'{dl_bytes / MB / dl_sec:.1f}' if dl_sec > 0 else '-'
        up_sec = sum(float(r.get('seconds') or 0) for r in rows if r['step'] == 'unpack')
        print(f"  {name:<45} {result:<12} {dl_sec:>9.0f} {rate:>7} {up_sec:>8.0f}")
    print(f'Timing of every attempt: {timing.path}', flush=True)


def run_pipeline(products, directory, post_cmd, parallel, session_factory, parallel_unpack=DEFAULT_PARALLEL_UNPACK):
    """
    Download every product (parallel at once) and run post_cmd on each complete one (parallel_unpack at once).
    The two have separate slots, so that an unpack does not hold up the next download.
    Returns the number of granules that are not finished (0 = all done).
    """
    directory = os.path.abspath(directory)
    os.makedirs(directory, exist_ok=True)
    products = list(products)
    timing = TimingLog(directory)
    stop_event = threading.Event()

    print(f'State of {len(products)} granules in {directory}:')
    _print_plan(products, directory)

    def handler(signum, frame):
        print(f'\nReceived signal {signum}: stopping; restart the same command to continue.', flush=True)
        stop_event.set()

    old_handlers = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            old_handlers[sig] = signal.signal(sig, handler)
    try:
        with ThreadPoolExecutor(max_workers=max(int(parallel), 1)) as download_pool, \
                ThreadPoolExecutor(max_workers=max(int(parallel_unpack), 1)) as unpack_pool:
            downloads = {download_pool.submit(download_granule, p, directory, session_factory, stop_event, timing): i
                         for i, p in enumerate(products)}
            results = ['interrupted'] * len(products)
            unpacks = {}
            for future in as_completed(downloads):
                i = downloads[future]
                results[i] = future.result()
                if results[i] == 'post':
                    if post_cmd:
                        unpacks[i] = unpack_pool.submit(unpack_granule, products[i], directory, post_cmd, stop_event, timing)
                    else:
                        results[i] = 'done'
            for i, future in unpacks.items():
                results[i] = future.result()
    finally:
        for sig, old in old_handlers.items():
            signal.signal(sig, old)

    _print_summary(products, results, timing)
    unfinished = sum(1 for r in results if r != 'done')
    if unfinished:
        print(f'{unfinished} of {len(products)} granules are NOT finished; run the same command again.', flush=True)
    else:
        print(f'All {len(products)} granules are finished.', flush=True)
    return unfinished
