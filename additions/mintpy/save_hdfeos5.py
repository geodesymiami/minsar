############################################################
# Program is part of MintPy                                #
# Copyright (c) 2013, Zhang Yunjun, Heresh Fattahi         #
# Author: Zhang Yunjun, 2016                               #
############################################################


import datetime as dt
import os
import re
from typing import Optional

import h5py
import numpy as np
from shapely import wkt as _wkt

from mintpy import info
from mintpy.objects import geometry, sensor, timeseries
from mintpy.utils import ptime, readfile, utils as ut

BOOL_ZERO = np.bool_(0)
INT_ZERO = np.int16(0)
FLOAT_ZERO = np.float32(0.0)
CPX_ZERO = np.complex64(0.0)
COMPRESSION = 'lzf'
UPDATE_X_MAX_AGE_DAYS = 31


################################################################
def read_template2inps(template_file, inps):
    """Read input template options into Namespace inps"""

    if not template_file:
        return inps, None

    print('read options from template file: '+os.path.basename(template_file))
    template = readfile.read_template(template_file)
    # keep a record of the source file so it can be written to attributes later
    template['_template_file'] = os.path.abspath(template_file)

    # Coherence-based network modification
    prefix = 'mintpy.save.hdfEos5.'

    key = prefix+'update'
    if key in template.keys() and template[key] == 'yes':
        inps.update = True

    key = prefix+'subset'
    if key in template.keys() and template[key] == 'yes':
        inps.subset = True

    return inps, template


################################################################
def prep_metadata(ts_file, geom_file, template=None, print_msg=True):
    """Prepare metadata for HDF-EOS5 file."""
    # read metadata from ts_file
    ts_obj = timeseries(ts_file)
    ts_obj.open(print_msg=False)
    meta = dict(ts_obj.metadata)

    # read metadata from template_file
    if template:
        for key, value in template.items():
            if not key.startswith(('mintpy', 'isce')):
                meta[key] = value

        # add full template contents into metadata with prefix cfg
        meta['cfg.template_file'] = template.get('_template_file', '')
        for key, value in template.items():
            if key.startswith('_'):
                continue
            # skip entries set to auto
            val_str = value.lower() if isinstance(value, str) else ''
            if 'auto' in key.lower() or 'auto' in val_str:
                continue
            meta[f'cfg.{key}'] = value

    # grab unavco metadata
    unavco_meta = metadata_mintpy2unavco(meta, ts_obj.dateList, geom_file)
    if print_msg:
        print('## UNAVCO Metadata:')
        print('-----------------------------------------')
        info.print_attributes(unavco_meta)
        print('-----------------------------------------')

    # update metadata from unavco metadata
    meta.update(unavco_meta)

    # the directory wins over looks inherited from an input HDFEOS file
    method = he5_method_filename_token(meta['post_processing_method'])
    if method in ('mintpy', 'miaplpy'):
        looks = dir_looks(ts_file, method) or meta.get('post_processing_looks')
        if looks:
            meta['post_processing_looks'] = looks
    else:
        meta.pop('post_processing_looks', None)
    meta['FILE_TYPE'] = 'HDFEOS'

    return meta

################################################################
def corners_to_wkt_polygon(footprint_corners):
    """Convert a list of (lat, lon) tuples to a WKT-formatted POLYGON string

    Parameters: footprint_corners - list of (lat, lon) tuples, must be ordered and closed (first == last)
    Returns:    polygon           - str, WKT format POLYGON
    """
    # Ensure the polygon is closed
    if footprint_corners[0] != footprint_corners[-1]:
        footprint_corners = footprint_corners + [footprint_corners[0]]
    polygon = "POLYGON((" + ",".join([f"{lon} {lat}" for lat, lon in footprint_corners]) + "))"
    return polygon

###############################################
def valid_corners(lat_data, lon_data):
    """(lat, lon) of the four image corners, clockwise from top-left.

    A corner without geometry (NaN, e.g. not covered by a burst) is taken from the nearest pixel that has it.
    """
    last_row, last_col = lat_data.shape[0] - 1, lat_data.shape[1] - 1
    valid = np.isfinite(lat_data) & np.isfinite(lon_data)
    if not valid.any():
        raise ValueError('no valid latitude / longitude in the geometry file')
    rows = cols = None
    corners = []
    for row, col in ((0, 0), (0, last_col), (last_row, last_col), (last_row, 0)):
        if not valid[row, col]:
            if rows is None:
                rows, cols = np.nonzero(valid)
            nearest = np.argmin((rows - row) ** 2 + (cols - col) ** 2)
            row, col = rows[nearest], cols[nearest]
        corners.append((lat_data[row, col], lon_data[row, col]))
    return corners


###############################################
def polygon_corners_string(polygon_str: str) -> str:
    """
    Return corners from the polygon as S0081W09112_S0081W09130_S0100W09130_S0100W09112
    """

    def fmt_lat(lat: float) -> str:
        val = int(round(abs(lat) * 100))              # keep 2 decimals
        return f"{'N' if lat >= 0 else 'S'}{val:04d}" # 2 deg digits + 2 decimals

    def fmt_lon(lon: float) -> str:
        val = int(round(abs(lon) * 100))
        return f"{'E' if lon >= 0 else 'W'}{val:05d}" # 3 deg digits + 2 decimals

    poly = _wkt.loads(polygon_str)

    # polygon vertices in counter-clockwise order starting SW, drop duplicate last point
    coords = list(poly.exterior.coords)[:-1]
    corners = [(lat, lon) for lon, lat in coords]
    parts = [f"{fmt_lat(lat)}{fmt_lon(lon)}" for (lat, lon) in corners]

    corners_str = "_".join(parts)

    return  corners_str

###############################################
def metadata_mintpy2unavco(meta_in, dateList, geom_file):
    """Convert metadata from mintpy format into unavco format."""
    # Extract UNAVCO format metadata from MintPy attributes dictionary and dateList
    meta = {}
    for key in meta_in.keys():
        meta[key] = meta_in[key]
        for prefix in ['unavco.', 'hdfeos5.']:
            if prefix in key.lower():
                key2 = key.lower().split(prefix)[1]
                meta[key2] = meta_in[key]

    unavco_meta = dict()

    #################################
    # Required metadata
    #################################
    # Given manually
    # mission
    # ERS,ENV,S1,RS1,RS2,CSK,TSX,JERS,ALOS,ALOS2
    try:
        unavco_meta['mission'] = sensor.get_unavco_mission_name(meta) or nisar_mission_name(meta)
    except ValueError:
        print('Missing required attribute: mission')

    # beam_mode/swath
    unavco_meta['beam_mode'] = meta['beam_mode']
    unavco_meta['beam_swath'] = int(meta.get('beam_swath', '0'))

    # relative_orbit, or track number
    try:
        unavco_meta['relative_orbit'] = int(meta['relative_orbit'])

    except ValueError:
        try:
            geom_meta = readfile.read_attribute(geom_file)         # FA 12/22: for TSX meta does not have relative_orbit attribute
            unavco_meta['relative_orbit'] = int(geom_meta['unavco.relative_orbit'])
        except ValueError:
            print('Missing required attribute: relative_orbit')

    # processing info
    unavco_meta['processing_type'] = 'LOS_TIMESERIES'
    unavco_meta['processing_software'] = meta.get('PROCESSOR', 'isce')

    # Grabbed by script
    # date info
    unavco_meta['first_date'] = dt.datetime.strptime(dateList[0], '%Y%m%d').isoformat()[0:10]
    unavco_meta['last_date'] = dt.datetime.strptime(dateList[-1], '%Y%m%d').isoformat()[0:10]

    # footprint
    lons = [float(meta['LON_REF1']),
            float(meta['LON_REF3']),
            float(meta['LON_REF4']),
            float(meta['LON_REF2']),
            float(meta['LON_REF1'])]

    lats = [float(meta['LAT_REF1']),
            float(meta['LAT_REF3']),
            float(meta['LAT_REF4']),
            float(meta['LAT_REF2']),
            float(meta['LAT_REF1'])]

    # convert UTM to lat/lon
    if not meta_in.get('Y_UNIT', 'degrees').lower().startswith('deg'):
        lats, lons = ut.utm2latlon(meta_in, easting=lons, northing=lats)

    unavco_meta['scene_footprint'] = "POLYGON((" + ",".join(
        [f'{lon} {lat}' for lon, lat in zip(lons, lats)]) + "))"

    unavco_meta['history'] = dt.datetime.utcnow().isoformat()[0:10]

    #################################
    # Recommended metadata
    #################################
    unavco_meta['first_frame'] = int(meta.get('first_frame', 0))
    unavco_meta['last_frame'] = int(meta.get('last_frame', unavco_meta['first_frame']))

    unavco_meta['atmos_correct_method']   = meta.get('atmos_correct_method', 'None')

    # Preserve post_processing_method from input HDFEOS / stack metadata when present.
    # Do not infer from cwd alone: geocode.py and other CLIs are often run from a neutral
    # working directory, so os.getcwd() would wrongly force MintPy for MiaplPy stacks.
    _ppm = meta.get('post_processing_method')
    if _ppm is not None and str(_ppm).strip() and str(_ppm).strip().lower() not in ('none', 'unknown'):
        unavco_meta['post_processing_method'] = str(_ppm).strip()
    elif 'miaplpy' in os.getcwd().lower():
        unavco_meta['post_processing_method'] = 'MiaplPy'
    elif geom_file and 'miaplpy' in os.path.normpath(str(geom_file)).lower():
        unavco_meta['post_processing_method'] = 'MiaplPy'
    else:
        unavco_meta['post_processing_method'] = 'MintPy'
    unavco_meta['processing_dem'] = meta.get('processing_dem', 'Unknown')
    unavco_meta['unwrap_method']  = meta.get('unwrap_method', 'Unknown')

    # Grabbed by script
    unavco_meta['flight_direction'] = meta.get('ORBIT_DIRECTION', 'Unknown')[0].upper()

    if meta['ANTENNA_SIDE'] == '-1':
        unavco_meta['look_direction'] = 'R'
    else:
        unavco_meta['look_direction'] = 'L'

    unavco_meta['polarization'] = meta.get('POLARIZATION', 'Unknown')
    unavco_meta['prf'] = float(meta.get('PRF', '0'))
    unavco_meta['wavelength'] = float(meta['WAVELENGTH'])

    #################################
    # insarmaps metadata
    #################################
    # footprint for actual data coverage in lat/lon bounding box.
    if 'Y_FIRST' in meta.keys():
        # time-series in geo-coordinates
        N = float(meta['Y_FIRST'])
        W = float(meta['X_FIRST'])
        S = N + float(meta['Y_STEP']) * int(meta['LENGTH'])
        E = W + float(meta['X_STEP']) * int(meta['WIDTH'])
        unavco_meta['data_footprint'] = ut.snwe_to_wkt_polygon([S, N, W, E])

    else:
        # time-series in radar-coordinates
        geom_meta = readfile.read_attribute(geom_file)
        geom_dset_list = readfile.get_dataset_list(geom_file)
        # potential extra geometry file (for roipac/gamma)
        geo_geom_file = os.path.join(os.path.dirname(geom_file), 'geometryGeo.h5')

        if 'Y_FIRST' not in geom_meta.keys() and 'latitude' in geom_dset_list:
            # geometry in radar-coodinates (isce/doris)
            lat_data = readfile.read(geom_file, datasetName='latitude')[0]
            lon_data = readfile.read(geom_file, datasetName='longitude')[0]

            # set pixels with invalid value or zero to nan
            lat_data[np.abs(lat_data) == 90] = np.nan
            lat_data[lat_data == 0] = np.nan
            lon_data[lon_data == 0] = np.nan

            # S, N = np.nanmin(lat_data), np.nanmax(lat_data)
            # W, E = np.nanmin(lon_data), np.nanmax(lon_data)
            # unavco_meta['data_footprint'] = ut.snwe_to_wkt_polygon([S, N, W, E])

            footprint_corners = valid_corners(lat_data, lon_data)
            unavco_meta['data_footprint'] = corners_to_wkt_polygon(footprint_corners)
            unavco_meta['scene_footprint'] = corners_to_wkt_polygon(footprint_corners)

        elif os.path.isfile(geo_geom_file):
            # geometry in geo-coordinates (roipac/gamma)
            geom_meta = readfile.read_attribute(geo_geom_file)

            N = float(geom_meta['Y_FIRST'])
            W = float(geom_meta['X_FIRST'])
            S = N + float(geom_meta['Y_STEP']) * int(geom_meta['LENGTH'])
            E = W + float(geom_meta['X_STEP']) * int(geom_meta['WIDTH'])
            unavco_meta['data_footprint'] = ut.snwe_to_wkt_polygon([S, N, W, E])

        else:
            msg = 'WARNING: "data_footprint" is NOT assigned, '
            msg += 'due to the lack of X/Y_FIRST attributes and latitude/longitde datasets.'
            print(msg)

    return unavco_meta


def get_orbit_direction_str(metadata):
    # First check for ORBIT_DIRECTION
    orbit_direction = metadata.get('ORBIT_DIRECTION', None)
    if orbit_direction is not None:
        orbit_direction = orbit_direction.upper()    # NISAR: 'Ascending'
    
    # # If not found, check for flight_direction
    # if orbit_direction is None:
    #     orbit_direction = metadata.get('flight_direction', None)
    
    # If neither exists, infer from HEADING
    if orbit_direction is None:
        heading_angle = metadata.get('HEADING', None)
        if heading_angle is not None:
            heading_angle = float(heading_angle) + 360.0
            if heading_angle > 150.0 and heading_angle < 210.0:
                orbit_direction = 'DESCENDING'
            else:
                orbit_direction = 'ASCENDING'

    if orbit_direction == 'ASCENDING':
        str = 'asc'
    elif orbit_direction == 'DESCENDING':
        str = 'desc'
    else:
        raise ValueError('Cannot determine orbit direction from metadata. '
                        'Expected ORBIT_DIRECTION or HEADING attribute.')
    
    return str


def use_x_placeholder_for_update(last_date_ymd: str, today: 'dt.date', max_age_days: int) -> bool:
    """If True, use XXXXXXXX in output filename; if False, use real YYYYMMDD end date.

    last_date_ymd: last SAR date as YYYY-MM-DD (metadata last_date / first 10 chars of ISO).
    """
    last = dt.datetime.strptime(last_date_ymd[0:10], '%Y-%m-%d').date()
    return (today - last).days <= max(0, int(max_age_days))


_HE5_METHOD_LOWERCASE = frozenset({"mintpy", "miaplpy", "sarvey"})


def he5_method_filename_token(value) -> str:
    """Filename token from post_processing_method.

    Keep camelCase labels (dolphinAuto, dispS1). Hyphenated labels become
    camelCase (disp-s1 -> dispS1). Historic MintPy/MiaplPy/sarvey stay lowercase.
    """
    token = str(value).strip() if value is not None else ""
    if not token:
        token = "MintPy"
    compact = token.lower().replace("-", "").replace("_", "")
    if compact in _HE5_METHOD_LOWERCASE:
        return compact
    parts = [p for p in re.split(r"[-_\s]+", token) if p]
    if len(parts) == 1:
        return token
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def nisar_mission_name(meta):
    """'NISAR' for NISAR attributes (MintPy's sensor table has no NISAR), else None."""
    value = meta.get('mission', meta.get('PLATFORM', ''))
    return 'NISAR' if value.upper() == 'NISAR' else None


def dir_looks(path, method):
    """From the directory name in path: <az>-<rg> of mintpy_<az>-<rg>[_...] (looks), <ministack>-<az>-<rg> of
    miaplpy_<ministack>-<az>-<rg>[_...] (ministack size and window); None if there is no such directory."""
    numbers = 3 if method == 'miaplpy' else 2
    pattern = rf'{method}_([0-9]{{1,3}}(?:-[0-9]{{1,3}}){{{numbers - 1}}})(_|$)'
    for part in os.path.abspath(path).split(os.sep):
        match = re.match(pattern, part)
        if match:
            return match.group(1)
    return None


def get_output_filename(
    metadata,
    template,
    suffix=None,
    update_mode=False,
    subset_mode=False,
    today: Optional[dt.date] = None,
):
    """Get output file name of HDF-EOS5 time-series file."""
    SAT = metadata['mission']
    SW = metadata['beam_mode']
    orbit_direction_str = get_orbit_direction_str(metadata)
    method_str = he5_method_filename_token(metadata.get('post_processing_method', 'MintPy'))
    # dolphin: <ministack>-<window>-<strides>, e.g. dolphin_15-25-25-20-20
    if (method_str in ('mintpy', 'miaplpy') or method_str.startswith('dolphin')) and metadata.get('post_processing_looks'):
        method_str = f"{method_str}_{metadata['post_processing_looks']}"
    if metadata['beam_swath']:
        SW += str(metadata['beam_swath'])
    RELORB = "{:03d}".format(int(metadata['relative_orbit']))

    DATE1 = dt.datetime.strptime(metadata['first_date'], '%Y-%m-%d').strftime('%Y%m%d')
    DATE2 = dt.datetime.strptime(metadata['last_date'], '%Y-%m-%d').strftime('%Y%m%d')
    if update_mode:
        _today = today if today is not None else dt.date.today()
        # NOTE: 31-day threshold is intentionally hardwired for now.
        # If needed in the future, this can be made configurable via template.
        if use_x_placeholder_for_update(metadata['last_date'], _today, UPDATE_X_MAX_AGE_DAYS):
            print(
                f'Update mode is ON, last_date={metadata["last_date"]} is within '
                f'{UPDATE_X_MAX_AGE_DAYS} days of today; using XXXXXXXX as endDate in filename.'
            )
            DATE2 = 'XXXXXXXX'
        else:
            print(
                f'Update mode is ON, but last_date={metadata["last_date"]} is older than '
                f'{UPDATE_X_MAX_AGE_DAYS} days vs today; using real end date in filename (not XXXXXXXX).'
            )

    if suffix:
        outName = f'{SAT}_{orbit_direction_str}_{RELORB}_{method_str}_{DATE1}-{DATE2}_{suffix}.he5'
    else:
        outName = f'{SAT}_{orbit_direction_str}_{RELORB}_{method_str}_{DATE1}-{DATE2}.he5'

    if subset_mode:
        print('Subset mode is enabled, put subset range info in output filename.')
        if 'Y_FIRST' in metadata.keys():
            # FA 12/2025: using new corners string
            # lat1 = float(metadata['Y_FIRST'])
            # lon0 = float(metadata['X_FIRST'])
            # lat0 = lat1 + float(metadata['Y_STEP']) * int(metadata['LENGTH'])
            # lon1 = lon0 + float(metadata['X_STEP']) * int(metadata['WIDTH'])

            # lat0Str = f'N{round(lat0*1e3):05d}'
            # lat1Str = f'N{round(lat1*1e3):05d}'
            # lon0Str = f'E{round(lon0*1e3):06d}'
            # lon1Str = f'E{round(lon1*1e3):06d}'

            # if lat0 < 0.0: lat0Str = f'S{round(abs(lat0)*1e3):05d}'
            # if lat1 < 0.0: lat1Str = f'S{round(abs(lat1)*1e3):05d}'
            # if lon0 < 0.0: lon0Str = f'W{round(abs(lon0)*1e3):06d}'
            # if lon1 < 0.0: lon1Str = f'W{round(abs(lon1)*1e3):06d}'

            # SUB = f'_{lat0Str}_{lat1Str}_{lon0Str}_{lon1Str}'

            polygon_str =  metadata.get('data_footprint')
            SUB = '_' + polygon_corners_string(polygon_str)

        else:
            polygon_str =  metadata.get('data_footprint')
            SUB = '_' + polygon_corners_string(polygon_str)

        fbase, fext = os.path.splitext(outName)

        if suffix:
            outName = fbase.removesuffix('_' + suffix) + SUB + '_' + suffix + fext
        else:
            outName = fbase + SUB + fext

    return outName


def create_hdf5_dataset(group, dsName, data, max_digit=55, compression=COMPRESSION):
    """Create HDF5 dataset and print out message."""

    msg = 'create dataset {d:<{w}}'.format(d=f'{group.name}/{dsName}', w=max_digit)
    msg += f' of {str(data.dtype):<10} in size of {data.shape} with compression={compression}'
    print(msg)

    if data.ndim == 1:
        dset = group.create_dataset(
            dsName,
            data=data,
            compression=compression,
        )

    elif data.ndim == 2:
        dset = group.create_dataset(
            dsName,
            data=data,
            chunks=True,
            compression=compression,
        )

    return dset


def write_hdf5_file(metadata, out_file, ts_file, tcoh_file, scoh_file, mask_file, geom_file, dem_err_file=None):
    """Write HDF5 file in HDF-EOS5 format."""

    ts_obj = timeseries(ts_file)
    ts_obj.open(print_msg=False)
    dateList = ts_obj.dateList
    numDate = len(dateList)

    # Open HDF5 File
    print(f'create HDF5 file: {out_file} with w mode')
    max_digit = 55

    with h5py.File(out_file, 'w') as f:

        ##### Group - Observation
        gName = 'HDFEOS/GRIDS/timeseries/observation'
        print(f'create group   /{gName}')
        group = f.create_group(gName)

        ## O1 - displacement
        dsName = 'displacement'
        dsShape = (numDate, ts_obj.length, ts_obj.width)
        dsDataType = np.float32
        msg = 'create dataset /{d:<{w}}'.format(d=f'{gName}/{dsName}', w=max_digit)
        msg += f' of {"float32":<10} in size of {dsShape} with compression={COMPRESSION}'
        print(msg)

        dset = group.create_dataset(
            dsName,
            shape=dsShape,
            maxshape=(None, dsShape[1], dsShape[2]),
            dtype=dsDataType,
            chunks=True,
            compression=COMPRESSION,
        )

        print('write data acquition by acquition ...')
        prog_bar = ptime.progressBar(maxValue=numDate)
        for i in range(numDate):
            dset[i, :, :] = readfile.read(ts_file, datasetName=dateList[i])[0]
            prog_bar.update(i+1, suffix=f'{i+1}/{numDate} {dateList[i]}')
        prog_bar.close()

        # attributes
        dset.attrs['Title'] = dsName
        dset.attrs['MissingValue'] = FLOAT_ZERO
        dset.attrs['_FillValue'] = FLOAT_ZERO
        dset.attrs['Units'] = 'meters'

        ## O2 - date
        dsName = 'date'
        data = np.array(dateList, dtype=np.bytes_)
        dset = create_hdf5_dataset(group, dsName, data)

        ## O3 - perp baseline
        dsName = 'bperp'
        data = np.array(ts_obj.pbase, dtype=np.float32)
        dset = create_hdf5_dataset(group, dsName, data)

        ##### Group - Quality
        gName = 'HDFEOS/GRIDS/timeseries/quality'
        print(f'create group   /{gName}')
        group = f.create_group(gName)

        ## Q1 - temporalCoherence
        dsName = 'temporalCoherence'
        # read
        data = readfile.read(tcoh_file)[0]
        # write
        dset = create_hdf5_dataset(group, dsName, data)
        # attributes
        dset.attrs['Title'] = dsName
        dset.attrs['MissingValue'] = FLOAT_ZERO
        dset.attrs['_FillValue'] = FLOAT_ZERO
        dset.attrs['Units'] = '1'

        ## Q2 - avgSpatialCoherence
        dsName = 'avgSpatialCoherence'
        # read
        data = readfile.read(scoh_file)[0]
        # write
        dset = create_hdf5_dataset(group, dsName, data)
        # attributes
        dset.attrs['Title'] = dsName
        dset.attrs['MissingValue'] = FLOAT_ZERO
        dset.attrs['_FillValue'] = FLOAT_ZERO
        dset.attrs['Units'] = '1'

        ## Q3 - mask
        dsName = 'mask'
        # read
        data = readfile.read(mask_file, datasetName='mask')[0]
        # write
        dset = create_hdf5_dataset(group, dsName, data)
        # attributes
        dset.attrs['Title'] = dsName
        dset.attrs['MissingValue'] = BOOL_ZERO
        dset.attrs['_FillValue'] = BOOL_ZERO
        dset.attrs['Units'] = '1'

        ## Q4 - demError
        if dem_err_file:
            dsName = 'demError'
            ds_list = readfile.get_dataset_list(dem_err_file)
            if 'dem' in ds_list:
                ds_in = 'dem'
            elif 'demErr' in ds_list:
                ds_in = 'demErr'
            else:
                ds_in = ds_list[0]
            data = readfile.read(dem_err_file, datasetName=ds_in)[0]
            ref_shape = (int(metadata['LENGTH']), int(metadata['WIDTH']))
            if data.shape != ref_shape:
                print(f'WARNING: demError shape {data.shape} != {ref_shape}; skip demError')
            else:
                dset = create_hdf5_dataset(group, dsName, data)
                dset.attrs['Title'] = dsName
                dset.attrs['MissingValue'] = FLOAT_ZERO
                dset.attrs['_FillValue'] = FLOAT_ZERO
                dset.attrs['Units'] = 'meters'

        ##### Group - Write Geometry
        # Required: height, incidenceAngle
        # Optional: rangeCoord, azimuthCoord, azimuthAngle, slantRangeDistance,
        #           waterMask, shadowMask
        gName = 'HDFEOS/GRIDS/timeseries/geometry'
        print(f'create group   /{gName}')
        group = f.create_group(gName)

        geom_obj = geometry(geom_file)
        geom_obj.open(print_msg=False)

        # add latitude/longitude if missing, e.g. ARIA/HyP3
        dsNames = geom_obj.datasetNames + ['latitude', 'longitude']
        dsNames = list(set(dsNames))

        for dsName in dsNames:
            # read
            if dsName in geom_obj.datasetNames:
                data = geom_obj.read(datasetName=dsName, print_msg=False)
            elif dsName == 'latitude':
                data = ut.get_lat_lon(metadata, dimension=2)[0]
            elif dsName == 'longitude':
                data = ut.get_lat_lon(metadata, dimension=2)[1]
            else:
                raise ValueError(f'Un-recognized dataset name: {dsName}!')

            # write
            dset = create_hdf5_dataset(group, dsName, data)

            # attributes
            dset.attrs['Title'] = dsName
            if dsName in ['height', 'slantRangeDistance', 'bperp']:
                dset.attrs['MissingValue'] = FLOAT_ZERO
                dset.attrs['_FillValue'] = FLOAT_ZERO
                dset.attrs['Units'] = 'meters'

            elif dsName in ['incidenceAngle', 'azimuthAngle', 'latitude', 'longitude']:
                dset.attrs['MissingValue'] = FLOAT_ZERO
                dset.attrs['_FillValue'] = FLOAT_ZERO
                dset.attrs['Units'] = 'degrees'

            elif dsName in ['rangeCoord', 'azimuthCoord']:
                dset.attrs['MissingValue'] = FLOAT_ZERO
                dset.attrs['_FillValue'] = FLOAT_ZERO
                dset.attrs['Units'] = '1'

            elif dsName in ['waterMask', 'shadowMask']:
                dset.attrs['MissingValue'] = BOOL_ZERO
                dset.attrs['_FillValue'] = BOOL_ZERO
                dset.attrs['Units'] = '1'

        # Write Attributes to the HDF File
        print('write metadata to root level')
        for key, value in iter(metadata.items()):
            f.attrs[key] = value

    print(f'finished writing to {out_file}')

    return out_file


################################################################
def save_hdfeos5(inps):

    inps, template = read_template2inps(inps.template_file, inps)

    # prepare metadata
    meta = prep_metadata(
        ts_file=inps.ts_file,
        geom_file=inps.geom_file,
        template=template,
        print_msg=True)

    # get output filename
    out_file = get_output_filename(
        metadata=meta,
        template=template,
        suffix=inps.suffix,
        update_mode=inps.update,
        subset_mode=inps.subset,
    )

    # write HDF5 File
    write_hdf5_file(
        metadata=meta,
        out_file=out_file,
        ts_file=inps.ts_file,
        tcoh_file=inps.tcoh_file,
        scoh_file=inps.scoh_file,
        mask_file=inps.mask_file,
        dem_err_file=inps.dem_err_file,
        geom_file=inps.geom_file)

    return
