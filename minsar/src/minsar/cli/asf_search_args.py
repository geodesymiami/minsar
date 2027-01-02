#!/usr/bin/env python3

from minsar.src.minsar.helper_functions import parse_polygon
from shapely.geometry import Polygon, box
import shapely.wkt
import asf_search as asf
from asf_search.constants import INTERNAL
import datetime
import csv
import sys
import argparse
import os
import re
from minsar.utils.exclude_season import parse_exclude_season, date_in_exclude_season
from minsar.utils.convert_bbox import _asf_vertex_url

INTERNAL.CMR_TIMEOUT = 90
workDir = 'SCRATCHDIR'

# Define the description and epilog of the script
EXAMPLE = """Command line client for searching with the ASF Federated API,
downloading data, and more.  See the options and
descriptions below for details and usage examples.
"""

epi = """
Usage Examples:
    These will do the search and download data:
    Sentinel-1(IW, standard interferomrtric wide swath):
        asf_search_args.py --processingLevel=SLC --start-date=2014-10-04 --end-date=2015-10-05 --intersectsWith='POLYGON((-77.98 0.78,-77.91 0.78,-77.91 0.85,-77.98 0.85,-77.98 0.78))' --relativeOrbit 142 --print
        asf_search_args.py --processingLevel=SLC --start-date=2014-10-04 --end-date=2015-10-05 --platform SENTINEL1 --print 
        asf_search_args.py --processingLevel=CSLC --start-date=20141004 --end-date=20151005 --intersectsWith='POLYGON((-77.98 0.78,-77.91 0.78,-77.91 0.85,-77.98 0.85,-77.98 0.78))' --print --dir=$SCRATCHDIR/CSLC
        asf_search_args.py --processingLevel=CSLC --start-date=2014-10-04 --end-date=2015-10-05 --intersectsWith='POLYGON((-77.98 0.78,-77.91 0.7881,-77.91 0.85,-77.98 0.85,-77.98 0.78))' --print --dir=$SCRATCHDIR/CSLC
        asf_search_args.py --processingLevel=BURST --relativeOrbit=142 --intersectsWith='Polygon((-78.09 0.6, -77.74 0.6, -77.74 0.83, -78.09 0.83, -78.09 0.6))' --start-date=2014-10-31 --end-date=2015-01-01 --print
        asf_search_args.py --processingLevel=SLC --start-date=2014-10-04 --end-date=2015-10-05 --relativeOrbit=170 --download --dir=$SCRATCHDIR/SLC --parallel=4
        asf_search_args.py --processingLevel=SLC --relativeOrbit=35 --intersectsWith='POLYGON((-121.84 36.2,-121.8 36.2,-121.8 36.28,-121.84 36.28,-121.84 36.2))' --start-date=2016-01-01 --end-date=2026-04-10 --exclude-season=1005-0320 --print
        asf_search_args.py --processingLevel=SLC --intersectsWith='POLYGON((-77.98 0.78,-77.91 0.78,-77.91 0.85,-77.98 0.85,-77.98 0.78))'
        asf_search_args.py --processingLevel=BURST --start-date=2014-10-04 --end-date=2015-12-31 --burst-id=349025 --download
    Stripmap (SM):
        asf_search_args.py --processingLevel=SLC --relativeOrbit 75 --intersectsWith='POLYGON((-24.5 14.8,-24.3 14.8,-24.3 15.1,-24.5 15.1,-24.5 14.8))' --start-date=2018-05-01 --end-date=2018-10-31 --beamMode=S6 --print
    ALOS-2 (ScanSAR L1.1; second line: unpack each granule as soon as it is downloaded, restartable):
        asf_search_args.py --processingLevel=1.1 --relativeOrbit 89 --intersectsWith='POLYGON((9.16 4.20,9.18 4.20,9.18 4.22,9.16 4.22,9.16 4.20))' --start-date=2014-10-04 --end-date=2015-12-31 --print
        asf_search_args.py --processingLevel=1.1 --relativeOrbit 89 --intersectsWith='POLYGON((9.16 4.20,9.18 4.20,9.18 4.22,9.16 4.22,9.16 4.20))' --start-date=2014-10-04 --end-date=2015-12-31 --dir=SLC_ORIG --download --post-download-cmd 'uncompress_and_rename_data.py {} --output-dir SLC --alos-stack'
    NISAR GUNW (interferograms; use --platform NISAR):
        asf_search_args.py --processingLevel=GUNW --platform NISAR --intersectsWith='POLYGON((...))' --flightDirection DESCENDING --print

    Polarization is "VV" always.
    """

def create_parser(iargs=None, namespace=None):
    """ Creates command line argument parser object. """
    parser = argparse.ArgumentParser(description=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter, epilog=epi)

    parser.add_argument('--intersectsWith', metavar='POLYGON', help='Poligon of the wanted area of interest to intersect with the search')
    parser.add_argument('--start-date', metavar='YYYY-MM-DD or YYYYMMDD', default=None, help='Start date of the search (preferred)')
    parser.add_argument('--end-date', metavar='YYYY-MM-DD or YYYYMMDD', default=None, help='End date of the search (preferred)')
    parser.add_argument('--start', metavar='YYYY-MM-DD or YYYYMMDD', default=None, help='Alias for --start-date')
    parser.add_argument('--end', metavar='YYYY-MM-DD or YYYYMMDD', default=None, help='Alias for --end-date')
    parser.add_argument('--processingLevel', dest='processing_level', choices=['SLC', 'CSLC', 'BURST', '1.1', 'DISP', 'GUNW', 'GSLC', 'RSLC'], default='SLC', help='Product type to download')
    parser.add_argument('--beamMode', dest='beam_mode',  default=None, help='Beam mode (IW, S1 to S7)')
    parser.add_argument('--flightDirection', choices=['ASC', 'DESC', 'ASCENDING', 'DESCENDING'], default=None, help='Flight direction of the satellite (ASCENDING or DESCENDING)')
    parser.add_argument('--relativeOrbit', dest='relative_orbit', type=int, default=None, metavar='ORBIT', help='Relative Orbit Path')
    parser.add_argument('--burst-id', nargs='*', type=str, metavar='BURST', default=None, help='Burst ID')
    parser.add_argument('--frame', type=_frame_list, metavar='FRAMES', help='frame number or comma list, e.g. 2800 or 2800,2850 (Default: None)')
    parser.add_argument('--fullcover', action='store_true', help='Download only full coverage of the search area (Default: False)')
    parser.add_argument('--first-covering-frame', action='store_true',
                        help='Keep only the lowest-numbered frame whose footprint fully covers the search area\n'
                             '(ALOS-2: one frame per date instead of every frame that touches the AOI)')
    parser.add_argument('--platform', nargs='?', default='S1', metavar='SENTINEL1, ALOS2, NISAR', help='Platform to search')
    parser.add_argument('--parallel', type=int, default=6, help='Number of parallel downloads (Default: 6)')
    parser.add_argument('--parallel-unpack', type=int, default=8, metavar='N', help='Number of --post-download-cmd run at once (Default: 8)')
    parser.add_argument('--print', dest='print', action='store_true', help='Print selected granules as CSV (one per line). Without --download, progress goes to stderr.')
    parser.add_argument('--download', action='store_true', help='Download the data')
    parser.add_argument('--dir', metavar='FOLDER', help='Specify path to download the data, if not specified, the data will be downloaded in SCRATCHDIR directory')
    parser.add_argument('--post-download-cmd', metavar='CMD', default=None,
                        help='Command run on each file as soon as its download is complete ({} = file path).\n'
                             'Restartable: finished files are skipped, interrupted downloads are resumed;\n'
                             'timing goes to <dir>/download_timing.txt')
    parser.add_argument('--timing', action='store_true', help='Restartable download with timing in <dir>/download_timing.txt (as --post-download-cmd, no command)')
    parser.add_argument('--exclude-season', metavar='MMDD-MMDD', default=None, help='Exclude scenes in a recurring inclusive seasonal window (supports year wrap), e.g. 1005-0320')

    if isinstance(iargs, argparse.Namespace):
        inps = iargs
    else:
        inps = parser.parse_args(iargs, namespace)

    # Normalize inps.platform to a list (safe for None, str, or list inputs)
    if getattr(inps, 'platform', None):
        if isinstance(inps.platform, str):
            inps.platform = [p.strip() for p in inps.platform.split(',') if p.strip()]
        elif isinstance(inps.platform, (list, tuple)):
            inps.platform = [p.strip() for p in inps.platform if isinstance(p, str) and p.strip()]
    else:
        inps.platform = []

    if "BURST" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.BURST
    elif "CSLC" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.CSLC
    elif "GUNW" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.GUNW
    elif "GSLC" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.GSLC
    elif "SLC" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.SLC
    elif "1.1" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.L1_1
    elif "DISP" in inps.processing_level:
        inps.processing_level = asf.PRODUCT_TYPE.DISP_S1
        inps.dataset = [asf.DATASET.OPERA_S1]
        inps.platform = []

    start_raw = inps.start_date or inps.start
    if start_raw:
        try:
            inps.start_date = datetime.datetime.strptime(start_raw, '%Y-%m-%d').date()
        except ValueError:
            inps.start_date = datetime.datetime.strptime(start_raw, '%Y%m%d').date()

    end_raw = inps.end_date or inps.end
    if end_raw:
        try:
            inps.end_date = datetime.datetime.strptime(end_raw, '%Y-%m-%d').date()
        except ValueError:
            inps.end_date = datetime.datetime.strptime(end_raw, '%Y%m%d').date()
    else:
        inps.end_date = datetime.datetime.now().date()

    if any(platform in inps.platform for platform in ['SENTINEL1', 'SENTINEL-1', 'S1', 'S-1', 'SENTINEL-1A', 'SENTINEL-1B']):
        inps.platform = asf.PLATFORM.SENTINEL1
        # CSLC is OPERA-S1 (Coregistered SLC); use OPERA_S1 dataset so we get only CSLC-S1, not SLC/GRD/OCN/RAW
        if inps.processing_level == asf.PRODUCT_TYPE.CSLC:
            inps.dataset = [asf.DATASET.OPERA_S1]
        elif hasattr(inps, 'dataset'):
            inps.dataset.append(asf.DATASET.SENTINEL1)
        else:
            inps.dataset = [asf.DATASET.SENTINEL1]
        inps.beam_swath = 'IW'

    elif any(p in inps.platform for p in ['ALOS-2', 'ALOS2']) or inps.processing_level==asf.PRODUCT_TYPE.L1_1:
        # platform = asf.PLATFORM.ALOS-2
        inps.platform = asf.PLATFORM.ALOS
        inps.processing_level=asf.PRODUCT_TYPE.L1_1
        inps.dataset = [asf.DATASET.ALOS_2]

    elif 'NISAR' in inps.platform:
        inps.platform = asf.PLATFORM.NISAR
        inps.dataset = asf.DATASET.NISAR

        if inps.processing_level == asf.PRODUCT_TYPE.SLC:
            # inps.processing_level = asf.PRODUCT_TYPE.GUNW
            inps.processing_level = asf.PRODUCT_TYPE.RSLC

    if inps.processing_level==asf.PRODUCT_TYPE.SLC:
        inps.polarization = ['VV','VV+VH']
    elif inps.processing_level==asf.PRODUCT_TYPE.BURST:
        inps.polarization = ['VV']
        inps.dataset = [asf.DATASET.SLC_BURST]
    elif inps.platform==asf.PLATFORM.NISAR:
        inps.polarization = None
    elif inps.platform==asf.PLATFORM.ALOS:
        inps.polarization = ['HH', 'HV']
    else:
        inps.polarization = ['VV', 'VV+VH']


    if inps.flightDirection:
        if inps.flightDirection in ['ASCENDING', 'ASC']:
            inps.flightDirection = asf.FLIGHT_DIRECTION.ASCENDING
        elif inps.flightDirection in ['DESCENDING', 'DESC']:
            inps.flightDirection = asf.FLIGHT_DIRECTION.DESCENDING

    if inps.download is not None:
        if inps.dir:
            inps.dir = os.path.expandvars(inps.dir)
            os.makedirs(inps.dir, exist_ok=True)
        else:
            inps.dir = os.getcwd()
    else:
        inps.dir = None

    if not inps.download:
        inps.print = True

    inps.exclude_season_bounds = parse_exclude_season(inps.exclude_season)

    return inps


def _parse_scene_date(product):
    """Parse acquisition date from ASF product properties."""
    props = getattr(product, "properties", {})
    for key in ("startTime", "sceneDate", "processingDate"):
        val = props.get(key)
        if not val:
            continue
        token = str(val)[:10]
        try:
            return datetime.datetime.strptime(token, "%Y-%m-%d").date()
        except ValueError:
            continue
    return None


def _filter_results_by_exclude_season(results, season_bounds):
    """Filter ASF results by optional recurring seasonal window."""
    if not season_bounds:
        return list(results), 0
    start_mmdd, end_mmdd = season_bounds
    filtered = []
    excluded_count = 0
    for product in results:
        scene_date = _parse_scene_date(product)
        if scene_date and date_in_exclude_season(scene_date, start_mmdd, end_mmdd):
            excluded_count += 1
            continue
        filtered.append(product)
    return filtered, excluded_count


def _dedupe_products_by_file_id(products):
    """Drop repeat catalog hits that share one file id.

    ALOS-2 dual-pol L1.1 granules match both HH and HV, so ASF returns the same zip twice.
    """
    seen = set()
    unique = []
    removed = 0
    for product in products:
        props = getattr(product, "properties", None) or {}
        file_id = props.get("fileID") or props.get("fileName") or props.get("sceneName")
        if file_id:
            key = str(file_id)
            if key in seen:
                removed += 1
                continue
            seen.add(key)
        unique.append(product)
    return unique, removed


def _nisar_release_rank(collection_name):
    """0 beta, 1 provisional, 2 validated, from the collection name (NISAR_L2_GSLC_PROVISIONAL_V1)."""
    name = str(collection_name or '')
    return 0 if '_BETA_' in name else 1 if '_PROVISIONAL_' in name else 2


def _nisar_mode(file_name):
    """Bandwidth mode and polarization field of a NISAR file name (GSLC 4005_DHDH, GUNW 4000_SH), or ''."""
    match = re.search(r'_(\d{4}_[A-Z]{2,4})_', str(file_name))
    return match.group(1) if match else ''


def _keep_one_nisar_version(products):
    """Keep one NISAR product per track, frame, mode and date (GSLC) or date pair (GUNW).

    The ASF holds several versions (beta, provisional, validated, urgent response).
    Standard production wins over urgent response, then validated over provisional over beta,
    then the latest processing date. The mode is in the key because a frame can be split into
    granules of different modes on one date (track 42 frame 71: 4005_DHDH north, 0005_NADV south).
    """
    best = {}
    for product in products:
        props = product.properties
        key = (props.get('pathNumber'), props.get('frameNumber'), _nisar_mode(props.get('fileName')), str(props.get('startTime'))[:10], str(props.get('stopTime'))[:10])
        rank = (props.get('productionConfiguration') != 'UR', _nisar_release_rank(props.get('collectionName')), str(props.get('processingDate')))
        if key not in best or rank > best[key][0]:
            best[key] = (rank, product)
    kept = {id(product) for _, product in best.values()}
    return [product for product in products if id(product) in kept]


def _frame_number(product):
    """Return the product's frame number as an int, or None."""
    props = getattr(product, "properties", None) or {}
    try:
        return int(props.get("frameNumber"))
    except (TypeError, ValueError):
        return None


def _frame_list(value):
    """Parse --frame: one frame number or a comma list (2800 or 2800,2850)."""
    try:
        return [int(frame) for frame in value.split(',') if frame.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f'frame must be a number or comma list of numbers, got {value!r}')


def _filter_results_by_frame(products, frames):
    """Keep products whose frame number is in frames."""
    return [p for p in products if _frame_number(p) in frames]


def _select_first_covering_frame(products, intersects_with):
    """Keep only the lowest-numbered frame whose footprint fully covers the AOI.

    An AOI inside the overlap of two ALOS-2 frames matches both frames on every date.
    Returns (kept_products, chosen_frame); chosen_frame is None and all products are kept
    when no single frame covers the AOI.
    """
    aoi = shapely.wkt.loads(intersects_with.strip().strip("'\""))
    covering = set()
    for p in products:
        frame = _frame_number(p)
        if frame is not None and Polygon(p.geometry['coordinates'][0]).contains(aoi):
            covering.add(frame)
    if not covering:
        return products, None
    chosen = min(covering)
    return _filter_results_by_frame(products, [chosen]), chosen

def _vertex_url(inps):
    """Return the ASF Vertex URL of the search (Sentinel-1 SLC and bursts, ALOS-2 L1.1), or None."""
    if not inps.intersectsWith:
        return None
    if inps.processing_level == asf.PRODUCT_TYPE.BURST:
        dataset, params = 'SENTINEL-1%20BURSTS', []
    elif inps.processing_level == asf.PRODUCT_TYPE.SLC and inps.platform == asf.PLATFORM.SENTINEL1:
        dataset, params = 'SENTINEL-1', ['productTypes=SLC', 'beamModes=IW']
    elif inps.processing_level == asf.PRODUCT_TYPE.L1_1:
        dataset, params = 'ALOS-2', ['processingLevel=L1.1']
    else:
        return None
    wkt = inps.intersectsWith.strip().strip("'\"")
    lon_min, lat_min, lon_max, lat_max = shapely.wkt.loads(wkt).bounds
    wkt = re.sub(r'\s*,\s*', ',', re.sub(r'(?i)^polygon\s*', 'POLYGON', wkt))
    if inps.relative_orbit is not None:
        params += [f'relativeOrbit={inps.relative_orbit}', f'path={inps.relative_orbit}-']
    if inps.flightDirection:
        params.append(f'flightDirs={str(inps.flightDirection).capitalize()}')
    start = inps.start_date or '2014-01-01'
    return _asf_vertex_url(wkt, lat_min, lat_max, lon_min, lon_max, start, inps.end_date, dataset, extra_params=params)


def _write_vertex_files(inps):
    """Write the ASF Vertex URL of the search to vertex.txt in the current directory and the download directory."""
    url = _vertex_url(inps)
    if not url:
        return
    for directory in {os.path.abspath(os.getcwd()), os.path.abspath(inps.dir)}:
        with open(os.path.join(directory, 'vertex.txt'), 'w') as f:
            f.write(url + '\n')


def _csv_cell(value):
    """Keep one line per product and treat formula-like text as text."""
    text = ' '.join(str(value).splitlines())
    if text.lstrip().startswith(('=', '+', '-', '@')):
        try:
            float(text)
        except ValueError:
            return "'" + text
    return text


def _print_granules(products):
    """Print a stable header and one CSV row per selected ASF granule."""
    if not products:
        return
    fields = list(dict.fromkeys(
        key for product in products for key in product.properties
        if key not in ('centerLat', 'centerLon')
    ))
    # burst_download.bash uses the leading date and the file ID for filtering.
    if 'stopTime' in fields and 'fileID' in fields:
        fields = ['stopTime', 'fileID'] + [f for f in fields if f not in ('stopTime', 'fileID')]
    writer = csv.writer(sys.stdout, lineterminator='\n')
    writer.writerow(_csv_cell(key) for key in fields)
    for product in products:
        writer.writerow(_csv_cell(product.properties.get(key, '')) for key in fields)


def main(iargs=None, namespace=None):
    """Main function to execute the search and download."""
    inps = create_parser(iargs, namespace)

    progress = sys.stdout if inps.download else sys.stderr
    print("Searching for data...\n", file=progress)

    results = asf.search(
        platform=inps.platform,
        processingLevel=inps.processing_level,
        start=inps.start_date,
        end=inps.end_date,
        intersectsWith=inps.intersectsWith,
        flightDirection=inps.flightDirection,
        beamMode=inps.beam_mode,
        relativeOrbit=inps.relative_orbit,
        relativeBurstID=inps.burst_id,
        polarization=inps.polarization,
        dataset=inps.dataset,
    )

    result_list, excluded_count = _filter_results_by_exclude_season(results, inps.exclude_season_bounds)
    print(f"Found {len(results)} results.", file=progress)
    if inps.exclude_season_bounds:
        print(f"After --exclude-season={inps.exclude_season}: {len(result_list)} results (excluded {excluded_count}).", file=progress)
    result_list, duplicate_count = _dedupe_products_by_file_id(result_list)
    if duplicate_count:
        print(f"After removing duplicate file ids: {len(result_list)} results (removed {duplicate_count}).", file=progress)
    if inps.processing_level in (asf.PRODUCT_TYPE.GUNW, asf.PRODUCT_TYPE.GSLC):
        result_list = _keep_one_nisar_version(result_list)
        print(f"After keeping one version per date or date pair: {len(result_list)} results.", file=progress)
    if inps.frame is not None:
        result_list = _filter_results_by_frame(result_list, inps.frame)
        print(f"After --frame={','.join(map(str, inps.frame))}: {len(result_list)} results.", file=progress)
    if inps.first_covering_frame and inps.intersectsWith:
        frames = sorted({f for f in map(_frame_number, result_list) if f is not None})
        result_list, chosen = _select_first_covering_frame(result_list, inps.intersectsWith)
        if chosen is None:
            print(f"No single frame covers the AOI; keeping all frames {frames}.", file=progress)
        else:
            print(f"Frames {frames} found; keeping frame {chosen}, the first that covers the AOI: {len(result_list)} results.", file=progress)

    ######### Check full coverage if requested #########
    if inps.fullcover:
        print(f"Checking full coverage of the search area for {len(result_list)} results...", file=progress)
        region = parse_polygon(inps.intersectsWith)
        bbox = box(region[0], region[2], region[1], region[3])
        kept = []
        for r in result_list:
            shape_coords = r.geometry['coordinates'][0]
            polygon = Polygon(shape_coords)
            if polygon.contains(bbox):
                kept.append(r)
        result_list = kept

    if inps.print:
        _print_granules(result_list)

    if inps.download == True:
        print(f"Downloading {len(result_list)} results...")
        print(f"Parallel: {inps.parallel}")
        print(f"Download directory: {inps.dir}")
        _write_vertex_files(inps)
        if not result_list:
            print("Done")
            return result_list
        if inps.post_download_cmd or inps.timing:
            from minsar.utils.granule_pipeline import run_pipeline
            unfinished = run_pipeline(result_list, inps.dir, inps.post_download_cmd, inps.parallel, asf.ASFSession,
                                      parallel_unpack=inps.parallel_unpack)
            if unfinished:
                raise SystemExit(1)
            print("Done")
            return result_list
        download_obj = results
        if len(result_list) != len(results):
            try:
                download_obj = results.__class__(result_list)
            except Exception:
                download_obj = None
        if download_obj is not None:
            download_obj.download(
                path = inps.dir,
                session = asf.ASFSession(),
                processes = inps.parallel
            )
        else:
            session = asf.ASFSession()
            for product in result_list:
                product.download(path=inps.dir, session=session)
        print("Done")
        return result_list

    print("Done.", file=progress)
    return results


if __name__ == "__main__":
    main()