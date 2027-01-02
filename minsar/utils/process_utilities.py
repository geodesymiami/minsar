#! /usr/bin/env python3
###############################################################################
#
# Project: Utilities for process_rsmas.py
# Author: Falk Amelung and Sara Mirzaee
# Created: 10/2018
#
###############################################################################

from __future__ import print_function
import os
import sys
import glob
import configparser
import argparse
import numpy as np
import h5py
import math
import re
from pathlib import Path
from natsort import natsorted
import xml.etree.ElementTree as ET
import shutil
from shapely import wkt as _wkt
from minsar.objects.dataset_template import Template
from minsar.utils.sar_platform import move_search_defaults, search_prefix
from minsar.objects.auto_defaults import PathFind, queue_config_file
from minsar.utils import memory_units
from mintpy.utils import readfile
import time, datetime

pathObj = PathFind()


def _platform_token(value):
    """First platform token, with an inline comment removed."""
    text = str(value or '').split('#', 1)[0].strip()
    token = text.split()[0] if text else ''
    return token.upper().replace('-', '')


def is_alos2_template(template):
    """True when the template selects ALOS-2 processing."""
    platform = _platform_token(template.get('asf.platform', ''))
    if platform not in ('', 'NONE'):
        return platform == 'ALOS2'
    return _platform_token(template.get('stripmapStack.sensor', '')) == 'ALOS2'


def is_nisar_template(template):
    """True when the template selects NISAR products."""
    return _platform_token(template.get('asf.platform', '')) == 'NISAR'


def stack_option(template, name, prefix='stripmap'):
    """Return a stack option, using alos2Stack when that value is set."""
    keys = [f'{prefix}Stack.{name}']
    if is_alos2_template(template):
        keys.insert(0, f'alos2Stack.{name}')
    for key in keys:
        value = template.get(key)
        if value not in (None, 'None', 'auto', ''):
            return value
    return template.get(keys[-1])


AREA_KEYS = ('minsar.aoi', 'mintpy.subset.lalo', 'miaplpy.subset.lalo')
REMOVED_AREA_KEYS = ('topsStack.boundingBox', 'alos2Stack.boundingBox')
REMOVED_KEYS = {
    'alos2Stack.swaths': 'alos2Stack.subswath = auto (swaths of the AOI) or a list, e.g. 1 2 3 4 5',
    'alos2Stack.startingSwath': 'alos2Stack.subswath = auto (swaths of the AOI) or a list, e.g. 2 3',
    'alos2Stack.endingSwath': 'alos2Stack.subswath = auto (swaths of the AOI) or a list, e.g. 2 3',
    'alos2Stack.numberOfSubsequentDates': 'alos2Stack.numConnections',
    'alos2Stack.doIonosphere': 'alos2Stack.ionosphere = yes / no',
    'alos2Stack.applyIonosphere': 'alos2Stack.ionosphere = yes / no',
}
ALOS2_WORKFLOWS = ('auto', 'interferogram', 'slc')


def is_area_given(value):
    """False for a missing value and for the placeholders auto, no, None and all zeros."""
    text = str(value or '').strip()
    if text.lower() in ('', 'auto', 'no', 'none'):
        return False
    numbers = re.findall(r'-?\d+(?:\.\d+)?', text)
    return not (numbers and all(float(number) == 0 for number in numbers))


def parse_subset_lalo(value, key='area'):
    """(S, N, W, E) of S:N,W:E."""
    try:
        lat, lon = str(value).replace(' ', '').split(',')
        south, north = (float(number) for number in lat.split(':'))
        west, east = (float(number) for number in lon.split(':'))
    except ValueError:
        raise ValueError(f'{key} must be S:N,W:E, got {value}')
    if south >= north or west >= east:
        raise ValueError(f'{key} must be S:N,W:E with S < N and W < E, got {value}')
    return south, north, west, east


def resolve_minsar_aoi(options):
    """(value, key) of the area that selects the download and ISCE data, (None, None) when no area is given.

    minsar.aoi, else mintpy.subset.lalo, else miaplpy.subset.lalo.
    """
    for key in AREA_KEYS:
        if is_area_given(options.get(key)):
            return str(options[key]).strip(), key
    return None, None


def get_minsar_aoi(options):
    """(S, N, W, E) of the area that selects the download and ISCE data."""
    value, key = resolve_minsar_aoi(options)
    if value is None:
        raise ValueError('no area: set minsar.aoi')
    return parse_subset_lalo(value, key)


SUBSWATH_LON_MARGIN_KM = 330   # beyond the AOI: wider than the three IW swaths; asf.relativeOrbit keeps the bursts on one track


def is_sentinel1_tops(options):
    """True for Sentinel-1 TOPS templates (not ALOS-2, not NISAR)."""
    return options.get('acquisition_mode', 'tops') == 'tops' and not is_alos2_template(options) and not is_nisar_template(options)


def tops_subswath_list(options):
    """topsStack.subswath as IW numbers, or None for auto (the swaths the AOI touches)."""
    value = str(options.get('topsStack.subswath', 'auto')).strip().strip("'\"")
    if value.lower() in ('', 'auto', 'none'):
        return None
    tokens = [token for token in re.split(r'[,\s]+', value) if token]
    if not tokens or any(token not in ('1', '2', '3') for token in tokens):
        raise ValueError(f'topsStack.subswath must be auto or swath numbers from 1 2 3, got {value!r}')
    return sorted({int(token) for token in tokens})


def tops_processing_snwe(options):
    """(S, N, W, E) that selects the Sentinel-1 bursts: minsar.aoi, widened in longitude when topsStack.subswath lists swaths."""
    south, north, west, east = get_minsar_aoi(options)
    if tops_subswath_list(options) is None:
        return south, north, west, east
    margin = SUBSWATH_LON_MARGIN_KM / (111.32 * max(math.cos(math.radians(max(abs(south), abs(north)))), 0.1))
    return south, north, round(max(west - margin, -180.0), 3), round(min(east + margin, 180.0), 3)


def check_removed_keys(options):
    """Raise for template keys that were removed or renamed, and for an unknown alos2Stack.workflow."""
    for key, replacement in REMOVED_KEYS.items():
        if key in options:
            raise ValueError(f'{key} is no longer a template option: use {replacement}')
    workflow = str(options.get('alos2Stack.workflow', 'auto')).strip()
    if workflow not in ALOS2_WORKFLOWS:
        raise ValueError(f"alos2Stack.workflow must be {' / '.join(ALOS2_WORKFLOWS)}, got {workflow!r}")


def check_area_keys(options):
    """Raise for removed boundingBox keys and for subsets outside minsar.aoi."""
    for key in REMOVED_AREA_KEYS:
        if is_area_given(options.get(key)):
            raise ValueError(f'{key} is no longer a template option: use minsar.aoi = S:N,W:E')
    aoi_value, aoi_key = resolve_minsar_aoi(options)
    if aoi_value is None:
        return
    south, north, west, east = parse_subset_lalo(aoi_value, aoi_key)
    for key in ('mintpy.subset.lalo', 'miaplpy.subset.lalo', 'dolphin.subset.lalo'):
        if key == aoi_key or not is_area_given(options.get(key)):
            continue
        sub_south, sub_north, sub_west, sub_east = parse_subset_lalo(options[key], key)
        if sub_south < south or sub_north > north or sub_west < west or sub_east > east:
            raise ValueError(f'{key} is not inside {aoi_key}: {options[key]} versus {aoi_value}')


##########################################################################


def cmd_line_parse(iargs=None, script=None):
    """Command line parser."""

    parser = argparse.ArgumentParser(description='MinSAR scripts parser')
    parser = add_common_parser(parser)

    if script == 'generate_download_command':
        parser = add_generate_download_command(parser)
    if script == 'create_runfiles':
        parser = add_create_runfiles(parser)
    if script == 'dem_rsmas':
        parser = add_download_dem(parser)
    if script == 'execute_runfiles':
        parser = add_execute_runfiles(parser)
    if script == 'export_amplitude_tif':
        parser = add_export_amplitude(parser)
    if script == 'email_results':
        parser = add_email_args(parser)
    if script == 'generate_chunk_template_files':
        parser = add_generate_chunk_template_files_args(parser)
    if script == 'smallbaseline_wrapper' or script == 'ingest_insarmaps' or script == 'miaplpy_wrapper':
        parser = add_notification(parser)

    inps = parser.parse_args(args=iargs)
    inps = create_or_update_template(inps)

    return inps


def add_common_parser(parser):
    commonp = parser.add_argument_group('General options:')
    commonp.add_argument('custom_template_file', nargs='?', help='custom template with option settings.\n')
    #commonp.add_argument('-v', '--version', action='version', version='%(prog)s 0.1')
    #commonp.add_argument('--submit', dest='submit_flag', action='store_true', help='submits job')
    #commonp.add_argument('--walltime', dest='wall_time', metavar="WALLTIME (HH:MM)",
    #                     help='walltime for submitting the script as a job')
    #commonp.add_argument("--queue", dest="queue", metavar="QUEUE", help="Name of queue to submit job to")
    #commonp.add_argument('--reserveNode', dest='reserve_node', type=int, default=1, help='number of nodes to reserve')
    #commonp.add_argument('--wait', dest='wait_time', default='00:00', metavar="Wait time (hh:mm)",
    #                     help="wait time to submit a job")
    #commonp.add_argument('--remora', dest='remora', action='store_true', help='use remora to get job information')

    return parser


def add_create_runfiles(parser):
    run_parser = parser.add_argument_group('create run files and jobs options:')
    run_parser.add_argument("--queue", dest="queue", metavar="QUEUE", help="Name of queue to submit job to")
    run_parser.add_argument('--jobfiles', dest='write_jobs', action='store_true',
                             help='writes the jobs corresponding to run files')
    run_parser.add_argument('--remora', dest='remora', action='store_true',
                             help='run job_submission.py with --remora option')
    run_parser.add_argument('--ignore_stack', dest='ignore_stack', action='store_true',
                             help='ignores existing stack by temporay renaming /coreg_secondarys to /tmp_coreg_secondarys')
    run_parser.add_argument('--reference-date', dest='reference_date', metavar='YYYYMMDD', help='stack reference date, overrides topsStack.referenceDate')
    run_parser.add_argument('--print-stack-options', dest='print_stack_options', action='store_true', help='print the stack options that must stay the same for a stack update and exit')
    return parser


def add_generate_download_command(parser):
    flag_parser = parser.add_argument_group('Download data options:')
    flag_parser.add_argument('--delta_lat', dest='delta_lat', default='0.0', type=float,
                             help='delta to add to latitude from boundingBox field, default is 0.0')
    flag_parser.add_argument('--parallel', dest='parallel', type=str,
                             help='determines whether a parallel download is required with a yes/no')
    flag_parser.add_argument('--processes', dest='processes', type=int,
                             help='specifies number of processes for the parallel download, if no value is provided then the number of processors from os.cpu_count() is used')

    return parser

def add_download_dem(parser):
    flag_parser = parser.add_argument_group('Download DEM flags:')
    flag_parser.add_argument('--ssara',
                             dest='flag_ssara',
                             action='store_true',
                             default=False,
                             help='run ssara_federated_query w/ grd output file, set as default [option for dem_rsmas.py]')
    flag_parser.add_argument('--boundingBox',
                             dest='flag_boundingBox',
                             action='store_true',
                             default=False,
                             help='run dem.py from isce using boundingBox as lat/long bounding box [option for dem_rsmas.py]')
    flag_parser.add_argument('--ssara_kml',
                             dest='flag_ssara_kml',
                             action='store_true',
                             default=False,
                             help='get boundingBox from ssara_*.kml file [option for dem_rsmas.py]')

    return parser


def add_execute_runfiles(parser):
    run_parser = parser.add_argument_group('Steps of ISCE run files')
    run_parser.add_argument('--start', dest='start_run', default=0, type=int,
                            help='starting run file number (default = 1).\n')
    run_parser.add_argument('--stop', dest='end_run', default=0, type=int,
                            help='stopping run file number.\n')
    run_parser.add_argument('--dostep', dest='step', type=int, metavar='STEP',
                            help='run processing at the # step only')
    run_parser.add_argument('--numBursts', dest='num_bursts', type=int, metavar='number of bursts',
                            help='number of bursts to calculate walltime')

    return parser


def add_export_amplitude(parser):
    products = parser.add_argument_group('Options for exporting geo/ortho-rectified products')
    products.add_argument('-f', '--file', dest='input_file', type=str, help='Input SLC')
    products.add_argument('-l', '--lat', dest='lat_file', type=str,
                          default='lat.rdr.ml', help='latitude file in radar coordinate')
    products.add_argument('-L', '--lon', dest='lon_file', type=str,
                          default='lon.rdr.ml', help='longitude file in radar coordinate')
    products.add_argument('-y', '--latStep', dest='lat_step', type=float,
                          help='output pixel size in degree in latitude.')
    products.add_argument('-x', '--lonStep', dest='lon_step', type=float,
                          help='output pixel size in degree in longitude.')
    products.add_argument('-r', '--resamplingMethod', dest='resampling_method', type=str, default='near',
                          help='Resampling method (gdalwarp resamplin methods)')
    products.add_argument('-t', '--type', dest='im_type', type=str, default='ortho',
                          help="ortho, geo")
    products.add_argument('--outDir', dest='out_dir', default='image_products', help='output directory.')

    return parser


def add_email_args(parser):
    em = parser.add_argument_group('Option for emailing insarmaps result.')
    em.add_argument('--mintpy', action='store_true', dest='email_mintpy_flag', default=False,
                    help='Email mintpy results')
    em.add_argument('--miaplpy', action='store_true', dest='email_miaplpy_flag', default=False,
                    help='Email miaplpy results')
    em.add_argument('--insarmaps', action='store_true', dest='email_insarmaps_flag', default=False,
                    help='Email insarmaps results')
    return parser

def add_generate_chunk_template_files_args(parser):
    arg = parser.add_argument_group('Options for generating  template file chunks.')
    arg.add_argument('--script', dest='bash_script', default='minsarApp.bash',
                      help='bash script for command creation [minsarApp.bash|run_workflow_bash] (default: %(default)s)')
    arg.add_argument('--latStep', dest='lat_step', type=float,  default=1.0,
                      help='chunk size in latitude [degrees] (default = 1.0)\n')
    arg.add_argument('--latMargin', dest='lat_margin', type=float,  default=0.1,
                          help='margin to latStep [degrees] (default = 0.1)\n')
    arg.add_argument('--start', dest='start_step', metavar='STEP',
                      help='start processing at the named step (default: %(default)s)')
    arg.add_argument('--end', dest='end_step', metavar='STEP',
                      help='end processing at the named step (default: %(default)s)')
    arg.add_argument('--dostep', dest='do_step', metavar='STEP',
                      help='run processing at the named step only')
    arg.add_argument('--wait', dest='wait_time', type=int,  default=30,
                      help='wait time between job submission [secs] (default: %(default)s)\n')
    return parser


def add_notification(parser):
    NO = parser.add_argument_group('Flags for emailing results.')
    NO.add_argument('--email', action='store_true', dest='email', default=False,
                    help='opt to email results')
    return parser


def add_process_rsmas(parser):
    STEP_LIST, STEP_HELP = pathObj.process_rsmas_help()

    prs = parser.add_argument_group('steps processing (start/end/step)', STEP_HELP)
    prs.add_argument('-H', dest='print_template', action='store_true',
                     help='print the default template file and exit.')
    prs.add_argument('--removeProjectDir', dest='remove_project_dir', action='store_true',
                     help='remove directory before download starts')
    prs.add_argument('--start', dest='start_step', metavar='STEP', default=STEP_LIST[0],
                     help='start processing at the named step, default: {}'.format(STEP_LIST[0]))
    prs.add_argument('--stop', dest='end_step', metavar='STEP', default=STEP_LIST[-1],
                     help='end processing at the named step, default: {}'.format(STEP_LIST[-1]))
    prs.add_argument('--dostep', dest='step', metavar='STEP',
                     help='run processing at the named step only')

    return parser


##########################################################################


def remove_directories(directories_to_delete):
    """ Removes given existing directories. """

    for directory in directories_to_delete:
        if os.path.isdir(directory):
            shutil.rmtree(directory)

    return None


##########################################################################


def get_project_name(custom_template_file):
    """ Restores project name from custom template file. """

    project_name = None
    if custom_template_file:
        project_name = os.path.splitext(
            os.path.basename(custom_template_file))[0]
    return project_name


##########################################################################


def split_project_name(project_name):
    """ splits project name into location name, satellite and direction, and track number. """

    location_name, sat_track = re.split('SenAT|SenDT',project_name)

    if 'SenAT' in project_name:
       sat_direction = 'SenAT'
    elif 'SenDT' in project_name:
       sat_direction = 'SenDT'
    else:
       raise Exception('ERROR project name must contain SenDT or SenAT')

    return location_name, sat_direction, sat_track

##########################################################################


def get_work_directory(work_dir, project_name):
    """ Sets the working directory under project name. """

    if not work_dir:
        if 'SCRATCHDIR' in os.environ and project_name:
            work_dir = os.getenv('SCRATCHDIR') + '/' + project_name
        else:
            work_dir = os.getcwd()
    work_dir = os.path.abspath(work_dir)

    return work_dir


##########################################################################


def create_or_update_template(inps_dict):
    """ Creates a default template file and/or updates it.
        returns the values in 'inps'
    """

    inps = inps_dict

    print('\n*************** Template Options ****************')
    # write default template

    print("Custom Template File: ", inps.custom_template_file)

    inps.project_name = get_project_name(inps.custom_template_file)
    print("Project Name: ", inps.project_name)

    inps.work_dir = get_work_directory(None, inps.project_name)
    print("Work Dir: ", inps.work_dir)

    if not os.path.exists(inps.work_dir):
        os.makedirs(inps.work_dir, exist_ok=True)
    # Creates default Template
    inps = create_default_template(inps)

    return inps


#########################################################################


def _downloaded_burst_dir(work_dir):
    """Return work_dir/BURST if it has data and SLC has no products (same rule as minsarApp.bash), else an empty string."""
    slc_dir = os.path.join(work_dir, "SLC")
    if glob.glob(os.path.join(slc_dir, "*.zip")) or glob.glob(os.path.join(slc_dir, "*.SAFE")):
        return ""
    burst_dir = os.path.join(work_dir, "BURST")
    return burst_dir if glob.glob(os.path.join(burst_dir, "*")) else ""


def _point_default_slc_dir_at_burst_download(inps):
    """Use BURST as the ISCE SLC directory when bursts were downloaded there and slcDir is still the SLC default."""
    download_dir = os.environ.get("MINSAR_DOWNLOAD_DIR", "").strip()
    if not download_dir and inps.prefix == "tops":
        download_dir = _downloaded_burst_dir(inps.work_dir)
    if not download_dir or os.path.basename(os.path.normpath(download_dir)) != "BURST":
        return
    slc_key = inps.prefix + "Stack.slcDir"
    current = str(inps.template.get(slc_key, "")).strip().strip("'\"")
    work_slc = os.path.normpath(os.path.join(inps.work_dir, "SLC"))
    current_exp = os.path.expanduser(os.path.expandvars(current)) if current else ""
    current_norm = os.path.normpath(current_exp) if current_exp else ""
    default_values = {"", "auto", "None", "./SLC", "SLC", work_slc, os.path.normpath("./SLC"), os.path.normpath("SLC")}
    if current in default_values or current_norm in default_values:
        inps.template[slc_key] = download_dir


#########################################################################


def create_default_template(temp_inps):
    """
    :param temp_inps: input parsed arguments
    :return Updated template file added to temp_inps.
    """
    inps = temp_inps

    inps.custom_template_file = os.path.abspath(inps.custom_template_file)

    inps.template_file = os.path.join(inps.work_dir, os.path.basename(inps.custom_template_file))

    # read custom template from file
    custom_tempObj = Template(inps.custom_template_file)

    if not 'acquisition_mode' in custom_tempObj.options:
        print('WARNING: "acquisition_mode" is not given --> default: tops   (available options: tops, stripmap)')
        inps.prefix = 'tops'
    else:
        inps.prefix = custom_tempObj.options['acquisition_mode']

    check_removed_keys(custom_tempObj.options)
    check_area_keys(custom_tempObj.options)

    # check for required options
    if is_nisar_template(custom_tempObj.options):
        required_template_keys = []
    elif is_alos2_template(custom_tempObj.options):
        required_template_keys = []
    else:
        required_template_keys = pathObj.required_template_options(inps.prefix)

    for template_key in required_template_keys:
        if template_key not in custom_tempObj.options:
            raise Exception('ERROR: {0} is required'.format(template_key))

    # find default values from minsar_template_defaults.cfg to assign to default_tempObj
    default_tempObj = Template(pathObj.auto_template)
    config_template = get_config_defaults(config_file='minsar_template_defaults.cfg')

    for each_section in config_template.sections():
        for (each_key, each_val) in config_template.items(each_section):
            status = (inps.prefix == 'tops' and each_key.startswith('stripmap')) or \
                     (inps.prefix == 'stripmap' and each_key.startswith('tops'))
            if status:
                default_tempObj.options.pop(each_key)
            else:
                default_tempObj.options.update({each_key: os.path.expandvars(each_val.strip("'"))})

    move_search_defaults(default_tempObj.options, search_prefix(custom_tempObj.options, inps.custom_template_file))
    inps.template = default_tempObj.options
    pathObj.set_isce_defaults(inps)
    # update default_temObj with custom_tempObj
    for key, value in custom_tempObj.options.items():
        if value not in [None, 'auto']:
            inps.template.update({key: os.path.expandvars(value.strip("'"))})

    _point_default_slc_dir_at_burst_download(inps)

    # # update template file if necessary
    # if not os.path.exists(inps.template_file):
    #     shutil.copyfile(inps.custom_template_file, inps.template_file)
    # else:
    #     # FA 12/22  I wonder why updating the template file here. This causes an error in `download_data.py if a *template file exist
    #     update_template_file(inps.template_file, custom_tempObj)
    # FA 2/2024:  Gives trouble in create_runfiles.py and create_html.py if corrupt *template in project_dir
    # FA 2/2024:  Try always copying and then updating. ATTENTION: Is that OK?
    # FA 7/2024:  I don't understand why update_template_file is called immeadiately after copying, as there can't be any changes?!?
    # FA 7/2024   I think the update_template_file command can be removed (inps.template_file is in project_dir).
    shutil.copyfile(inps.custom_template_file, inps.template_file)
    update_template_file(inps.template_file, custom_tempObj)


    if inps.prefix == 'tops' and not is_nisar_template(inps.template):
        # stackSentinel.py --bbox selects the bursts; nothing is cropped inside them
        inps.template['topsStack.boundingBox'] = ' '.join(str(number) for number in tops_processing_snwe(inps.template))
        swaths = tops_subswath_list(inps.template)
        inps.template['topsStack.subswath'] = ' '.join(str(swath) for swath in swaths) if swaths else '1 2 3'

    inps.cropbox = pathObj.grab_cropbox(inps)

    # build ssaraopt string from ssara options
    custom_tempObj.options.update(pathObj.correct_for_ssara_date_format(custom_tempObj.options))
    inps.ssaraopt = custom_tempObj.generate_ssaraopt_string()

    return inps


#########################################################################


def update_template_file(TEMP_FILE, custom_templateObj):
    """
    updates final template file in project directory based on custom template file
    :param TEMP_FILE: file to be updated
    :param custom_templateObj: custom template having extra or new options
    :return: updated file text
    """

    tempObj = Template(TEMP_FILE)

    update_status = False

    for key, value in custom_templateObj.options.items():
        if key not in tempObj.options or tempObj.options[key] != value:
            tempObj.options[key] = value
            update_status = True

    if update_status:
        print('Updating template file')
        fileText = '#####################################\n'
        for key, value in tempObj.options.items():
            fileText = fileText + "{:<42}".format(key) + "{:<15}".format("= {}".format(value.strip("'"))) + '\n'

        with open(TEMP_FILE, 'w') as file:
            file.writelines(fileText)
    else:
        print('template file exists: {}, no updates'.format(TEMP_FILE))

    return

#########################################################################

def write_template_file(TEMP_FILE, tempObj):
    """
    writes template file in project directory based on custom template file
    :param TEMP_FILE: file to be writtem
    :param tempObj:  template to be written
    :return: written file text
    """

    print('Updating template file')
    fileText = '#######################################\n'
    for key, value in tempObj.options.items():
         fileText = fileText + "{:<42}".format(key) + "{:<15}".format("= {}".format(value.strip("'"))) + '\n'

    with open(TEMP_FILE, 'w') as file:
        file.writelines(fileText)

    return

#########################################################################

def beautify_template_file(TEMP_FILE):
    """
    adds lines with ##### to template file
    """

    f = open(TEMP_FILE, 'r')
    lines = f.readlines()

    delimiter_list = ['asf.', 'ssaraopt', 'topsStack', 'stripmapStack', 'mintpy']

    i = 0
    i_last_insert = 0
    for item in delimiter_list:

        i = i_last_insert

        while (i  < len(lines)):
            if item in lines[i]:
                lines.insert(i,'#######################################\n')
                i_last_insert = i
                break
            i = i + 1

    f = open(TEMP_FILE, 'w')
    f.writelines(lines)

    return

##########################################s################################


def get_config_defaults(config_file='job_defaults.cfg'):
    """ Sets an optimized memory value for each job. """

    config_dir = pathObj.defaultdir
    config_file = os.path.join(config_dir, config_file)
    if not os.path.isfile(config_file):
        raise ValueError('job config file NOT found, it should be: {}'.format(config_file))

    if os.path.basename(config_file) in ('job_defaults.cfg', 'job_defaults_isce3.cfg'):

        fields = ['c_walltime', 's_walltime', 'seconds_factor', 'c_memory', 's_memory', 'num_threads', 'io_load',
                  'rerun_walltime_factor', 'switch_queue', 'rerun_walltime_factor_switch']
        with open(config_file, 'r') as f:
            lines = f.readlines()

        config = configparser.RawConfigParser()
        for line in lines:
            if line.startswith('#') or line.startswith('----'):
                continue
            # Strip trailing # comment for column count
            raw = line.strip()
            if '#' in raw:
                raw = raw[:raw.index('#')].strip()
            sections = raw.split()
            if len(sections) > 10:
                config.add_section(sections[0])
                for t in range(0, len(fields)):
                    config.set(sections[0], fields[t], sections[t + 1])
                config.set(sections[0], 'memory_grid', sections[13])
    else:
        config = configparser.ConfigParser(delimiters='=')
        config.optionxform = str
        config.read(config_file)

    return config


##########################################################################


def run_or_skip(custom_template_file):
    """ Checks if the custom template file exists. """

    if os.path.isfile(custom_template_file):
        if os.access(custom_template_file, os.R_OK):
            return 'run'
    else:
        return 'skip'


##########################################################################

def rerun_job_if_exit_code_140(run_file, inps_dict):
    """Find files that exited because walltime exceeed and run again with twice the walltime"""
    from minsar.job_submission import JOB_SUBMIT

    inps = inps_dict

    search_string = 'Exited with exit code 140.'
    files, job_files = find_completed_jobs_matching_search_string(run_file, search_string)

    if len(files) == 0:
        return

    rerun_file = create_rerun_run_file(job_files)

    wall_time = extract_walltime_from_job_file(job_files[0])
    memory = extract_memory_from_job_file(job_files[0])
    new_wall_time = multiply_walltime(wall_time, factor=2)

    print(new_wall_time)
    print(memory)

    for file in files:
        os.remove(file.replace('.o*', '.e*'))

    move_out_job_files_to_stdout(run_file)

    # renaming of stdout dir as otherwise it will get deleted in later move_out_job_files_to_stdout step
    stdout_dir = os.path.dirname(run_file) + '/stdout_' + os.path.basename(run_file)
    os.rename(stdout_dir, stdout_dir + '_pre_rerun')

    remove_last_job_running_products(run_file)
    #queuename = os.getenv('QUEUENAME')

    inps.wall_time = new_wall_time
    inps.work_dir = os.path.dirname(os.path.dirname(rerun_file))
    inps.out_dir = os.path.dirname(rerun_file)
    #inps.queue = queuename

    job_obj = JOB_SUBMIT(inps)
    job_obj.write_batch_jobs(batch_file=rerun_file)
    jobs = job_obj.submit_batch_jobs(batch_file=rerun_file)

    remove_zero_size_or_length_error_files(run_file=rerun_file)
    raise_exception_if_job_exited(run_file=rerun_file)
    concatenate_error_files(run_file=rerun_file, work_dir=os.path.dirname(os.path.dirname(run_file)))
    move_out_job_files_to_stdout(rerun_file)


##########################################################################


def create_rerun_run_file(job_files):
    """Write job file commands into rerun run file"""

    #run_file = '_'.join(job_files[0].split('_')[0:-1])
    #rerun_file = run_file + '_rerun'
    rerun_file = job_files[0] + '_rerun'

    try:
        os.remove(rerun_file)
    except OSError:
        pass

    files = natsorted(job_files)
    for file in job_files:
        command_line = get_line_before_last(file)
        print(command_line)
        with open(rerun_file, 'a+') as f:
            f.write(command_line)

    return rerun_file


##########################################################################


def extract_attribute_from_hdf_file(file, attribute):
    """
    extract attribute from an HDF5 file
    :param file: hdf file name
    :param attr: attribut to extracted
    :return Updated template file added to temp_inps.
    """

    with h5py.File(file, 'r') as f:
        metadata = dict(f.attrs)
        extracted_attribute = metadata[attribute]

    return extracted_attribute


##########################################################################


def extract_walltime_from_job_file(file):
    """ Extracts the walltime from an LSF (BSUB) job file """
    with open(file) as fr:
        lines = fr.readlines()
        for line in lines:
            if '#BSUB -W' in line:
                walltime = line.split('-W')[1]
                walltime = walltime.strip()
                return walltime
            if '#SBATCH -t' in line:
                walltime = line.split('-t')[1]
                walltime = walltime.strip()
                return walltime

##########################################################################

def extract_memory_from_job_file(file):
    """ Extracts the memory from an LSF (BSUB) job file """
    with open(file) as fr:
        lines = fr.readlines()
        for line in lines:
            if 'BSUB -R rusage[mem=' in line:
                memory = line.split('mem=')[1]
                memory = memory.split(']')[0]
                return memory
##########################################################################

def extract_queuename_from_job_file(file):
    """ Extracts the queue name from a SLURM (SBATCH) job file """
    with open(file) as fr:
        lines = fr.readlines()
        for line in lines:
            if '#SBATCH -p' in line:
                queue_name = line.split('-p')[1]
                queue_name = queue_name.strip()
                return queue_name
##########################################################################

def extract_step_name_from_stdout_name(job_name):
    """ Extracts the step name from a stdout name """
    job_name = os.path.basename(job_name).split('.o')[0]
    step_name = job_name.replace('run_','')
    if step_name.split('_')[-1].isdigit():
       step_name = '_'.join(step_name.split('_')[:-1])
    if step_name.split('_')[-1].isdigit():
       step_name = '_'.join(step_name.split('_')[:-1])
    if step_name.split('_')[0].isdigit():
       step_name = '_'.join(step_name.split('_')[1:])

    return step_name

##########################################################################

def extract_config_file_from_task_string(task):
    """ Extracts the config filename from a task string """

    try:
       config_file = task.split('configs/')[1].split('\n')[0]
    except:
       config_file =''

    return config_file

##########################################################################

def extract_date_string_from_config_file_name(config_file_name):
    """ Extracts the date string from config_file_name (last string if it does not contain date) """

    date_or_string1 = config_file_name.split('_')[-1]
    try:
       date_or_string0 = config_file_name.split('_')[-2]
    except:
      date_or_string0 = ''

    date_string = ''
    if date_or_string0.isdigit():
       date_string = date_or_string0 + '_'

    date_string = date_string + date_or_string1

    return date_string

##########################################################################
def extract_date_string_from_burst2safe_command(line):
    """gets the date from the line burst2safe S1_092585_IW2_20160506T165619_VV_5BD0-BURST  --keep-files --output-dir SLC"""
    burst_file = line.split(' ')[1]
    date_string_long = burst_file.split('_')[3]
    date_string = date_string_long[0:8]
    return date_string

##########################################################################
def get_line_before_last(file):
    """get the line before last from a file"""

    with open(file) as fr:
        lines = fr.readlines()

    line_before_last = lines[-2]

    return line_before_last

    return


##########################################################################


def find_completed_jobs_matching_search_string(run_file, search_string):
    """returns names of files that match seasrch strings (*.e files in run_files)."""

    files = glob.glob(run_file + '*.o*')
    file_list = []

    files = natsorted(files)
    for file in files:
        with open(file) as fr:
            lines = fr.readlines()
            for line in lines:
                if search_string in line:
                    file_list.append(file)

    file_list = natsorted(file_list)

    job_file_list = []
    for file in file_list:
        job_file = '_'.join(file.split('_')[0:-1]) + '.job'
        job_file_list.append(job_file)

    return file_list, job_file_list


##########################################################################


def raise_exception_if_job_exited(run_file):
    """Removes files with zero size or zero length (*.e files in run_files)."""

    files = glob.glob(run_file + '*.o*')

    # need to add for PBS. search_string='Terminated'
    search_string = 'Exited with exit code'

    files = natsorted(files)
    for file in files:
        with open(file) as fr:
            lines = fr.readlines()
            for line in lines:
                if search_string in line:
                    raise Exception("ERROR: {0} exited; contains: {1}".format(file, line))


##########################################################################


def concatenate_error_files(run_file, work_dir):
    """
    Concatenate error files to one file (*.e files in run_files).
    :param directory: str
    :param out_name: str
    :return: None
    """

    out_file = os.path.abspath(work_dir) + '/out_' + run_file.split('/')[-1] + '.e'
    if os.path.isfile(out_file):
        os.remove(out_file)

    out_name = os.path.dirname(run_file) + '/out_' + run_file.split('/')[-1] + '.e'

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)

    if not len(error_files) == 0:
        with open(out_name, 'w+') as outfile:
            for fname in error_files:
                outfile.write('#########################\n')
                outfile.write('#### ' + fname + ' \n')
                outfile.write('#########################\n')
                with open(fname) as infile:
                    outfile.write(infile.read())
                #os.remove(fname)

    Path(out_name).touch()
    shutil.copy(os.path.abspath(out_name), os.path.abspath(work_dir))
    #if os.path.exists(os.path.abspath(out_name)):
    #    shutil.copy(os.path.abspath(out_name), os.path.abspath(work_dir))

    return None


###############################################################################


def file_len(fname):
    """Calculate the number of lines in a file."""
    with open(fname, 'r') as file:
        return len(file.readlines())


##########################################################################

def remove_zero_size_or_length_error_files(run_file):
    """Removes files with zero size or zero length (*.e files in run_files)."""

    error_files = glob.glob(run_file + '*.e*') + glob.glob(run_file + '*.o*')
    error_files = natsorted(error_files)
    for item in error_files:
        if os.path.getsize(item) == 0:  # remove zero-size files
            os.remove(item)
        elif file_len(item) == 0:
            os.remove(item)  # remove zero-line files
    return None

##########################################################################

def remove_launcher_message_from_error_file(run_file):
    """Removes launcher message from *.e files produced by launcher """

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)

    for item in error_files:
        new_lines=[]
        f = open(item, 'r')
        lines = f.readlines()
        for line in lines:
            if not any(skip in line for skip in ['using /tmp/launcher', 'starting job on ']):
                new_lines.append(line)
        f.close()
        f = open(item, 'w')
        f.write(''.join(new_lines))
        f.close()
        Path(item).touch()

    return None

##########################################################################

def remove_ssh_warning_message_from_error_file(run_file):
    """Removes warning message from *.e files when invoking ssh """

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)

    for item in error_files:
        new_lines=[]
        f = open(item, 'r')
        lines = f.readlines()
        for line in lines:
            if not any(skip in line for skip in ['Warning: Permanently added']):
                new_lines.append(line)
        f.close()
        f = open(item, 'w')
        f.write(''.join(new_lines))
        f.close()
        Path(item).touch()

    return None

##########################################################################
##########################################################################

def remove_download_retry_lines_from_error_files(run_file):
    """Removes the retry messages of the ERA5 download from *.e files (a download that fails for good raises a Traceback)"""

    for item in natsorted(glob.glob(run_file + '*.e*')):
        with open(item, 'r') as f:
            lines = f.readlines()
        new_lines = [line for line in lines if not line.startswith(('Recovering from HTTP error', 'Recovering from connection error'))]
        if len(new_lines) != len(lines):
            with open(item, 'w') as f:
                f.writelines(new_lines)

##########################################################################
##########################################################################

def remove_timeout_error_files(run_file):
    """Removes error files from timed out jobs """

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)

    for item in error_files:
        new_lines=[]
        f = open(item, 'r')
        lines = f.readlines()
        for line in lines:
            if ('DUE TO TIME LIMIT ***' in line):
                os.remove(item)
        f.close()

    return None

##########################################################################


def remove_line_counter_lines_from_error_files(run_file):
    """Removes lines with e.g. 'line:   398' from *.e files (filter_coherence step)"""

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)
    for item in error_files:
        f = open(item, 'r')
        lines = f.read()
        if "\nline:" in lines:
           tmp_line = lines.replace(" ","")
           new_lines = re.sub(r"\nline:\d+","", tmp_line)
           f.close()
           f = open(item, 'w')
           f.write(new_lines)

    return None


##########################################################################


def remove_processing_line_from_error_files(run_file):
    """Drop ISCE 'processing line' progress from *.e files."""

    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)
    for item in error_files:
        with open(item, 'r') as f:
            lines = f.readlines()
        kept = [line for line in lines if 'processing line' not in line]
        with open(item, 'w') as f:
            f.write(''.join(kept))

    return None


##########################################################################


def remove_filter_progress_lines_from_error_files(run_file):
    """Drop psfilt header, progress and blank lines from *.e files (alos2Stack filt.py)."""

    # the header can follow the progress on the same line
    noise = re.compile(r"^\s*(progress:\s*\d+%)?\s*(\*\*\* Weighted power spectrum interferogram filter.*|#lines in the interferogram file:.*)?$")
    error_files = natsorted(glob.glob(run_file + '*.e*'))
    for item in error_files:
        with open(item, 'r') as f:
            lines = f.readlines()
        kept = [line for line in lines if not noise.match(line)]
        with open(item, 'w') as f:
            f.write(''.join(kept))

    return None


##########################################################################

def remove_dask_error_lines_from_error_files(run_file):

    """ Remove 23 lines for dask distributed.worker - ERROR """
    error_files = glob.glob(run_file + '*.e*')
    error_files = natsorted(error_files)
    for item in error_files:
        f = open(item, 'r')
        lines = f.readlines()
        count = 0
        skip_number = 23
        count_skip = 0
        skip = False
        new_lines=[]
        for line in lines:
            count += 1
            if skip:
               #print("YesSkip Line{}: {}".format(count, line.strip()))
               count_skip += 1
               if count_skip == skip_number:
                   skip = False
            else:
               if "distributed.worker - ERROR - Failed to communicate with scheduler during heartbeat" in line:
                   skip = True
                   count_skip = 0
                   #print("YesSkip Line{}: {}".format(count, line.strip()))
               else:
                   #print("NotSkip Line{}: {}".format(count, line.strip()))
                   new_lines.append(line)

        f = open(item, 'w')
        for line in new_lines:
            f.writelines(line)

    return None

##########################################################################

def remove_dask_error_lines_from_stdout_files(run_file):
    """ Removes lines in smallbaseline*.o that occasionaly occur"""

    stdout_files = glob.glob(run_file + '*.o*')
    stdout_files = natsorted(stdout_files)

    start_phrase = "Traceback (most recent call last):"
    end_phrase = "distributed.comm.core.CommClosedError"
    end_phrases = ["distributed.comm.core.CommClosedError", "tornado.iostream.StreamClosedError"]

    for item in stdout_files:
        f = open(item, 'r')
        lines = f.readlines()

        #start_index = next((i for i, line in enumerate(lines) if start_phrase in line), None)
        #end_index = next((i for i, line in enumerate(lines) if end_phrase in line), None)
        #if start_index is not None and end_index is not None:
        #   del lines[start_index:end_index+1]

        # Find all start and end indices
        start_indices = [i for i, line in enumerate(lines) if start_phrase in line]
        end_indices = [i for i, line in enumerate(lines) if search_for_end_phrases(end_phrases, line)]

        # Check if the number of start phrases matches the number of end phrases
        if len(start_indices) != len(end_indices):
            print("Mismatch in number of start and end phrases")
        else:
            # Remove blocks from last to first (to not mess up the indices)
            for start_index, end_index in zip(reversed(start_indices), reversed(end_indices)):
                del lines[start_index:end_index+1]

        with open(item, 'w') as file:
            file.writelines(lines)

    return None

def search_for_end_phrases(end_phrases, line):
    return any(phrase in line for phrase in end_phrases)

##########################################################################

def remove_last_job_running_products(run_file):
    error_files = glob.glob(run_file + '*.e*')
    job_files = glob.glob(run_file + '*.job')
    out_file = glob.glob(run_file + '*.o*')
    list_files = error_files + out_file + job_files
    if not len(list_files) == 0:
        for item in list_files:
            os.remove(item)
    return


##########################################################################


def move_out_job_files_to_stdout(run_file):
    """move the stdout file into stdout_files directory"""
    #job_files = glob.glob(run_file + '*.job')
    stdout_files = glob.glob(run_file + '*.o')

    if len(stdout_files) == 0:
        return

    dir_name = os.path.dirname(run_file)
    out_folder = dir_name + '/stdout_' + os.path.basename(run_file)
    if os.path.lexists(out_folder):
        if os.path.islink(out_folder):
            os.unlink(out_folder)
        elif os.path.isdir(out_folder):
            shutil.rmtree(out_folder)
        else:
            os.remove(out_folder)
    os.makedirs(out_folder, exist_ok=True)

    if len(stdout_files) >= 1:           #changed 9/2020. was 2 but unclear why
        for item in stdout_files:
            shutil.move(item, out_folder)

    return None


############################################################################


def make_run_list(work_dir):
    """ exports run files to a list: run_file_list. """

    run_list = glob.glob(os.path.join(work_dir, pathObj.rundir) + '/run_*')
    run_list = filter(lambda x: x.split(".")[-1] not in ['e', 'o', 'job'], run_list)
    run_list = natsorted(run_list)
    return run_list


############################################################################


def read_run_list(work_dir):
    """ reads from run_file_list. """

    runfiles = os.path.join(work_dir, 'run_files_list')
    run_file_list = []
    with open(runfiles, 'r') as f:
        new_f = f.readlines()
    for line in new_f:
        run_file_list.append(work_dir + '/run_files/' + line.split('/')[-1][:-1])

    return run_file_list


############################################################################


def xmlread(filename):
    """ Reads attributes from isce xml file """

    tree = ET.parse(filename)
    root = tree.getroot()
    value_node_spacecraft = None
    value_node_passdir = None
    node_component = root.find('component')
    for node in node_component:
        if node.get('name') == 'mission':  # mission=S1 or spacecraftname=Sentinel-1
            value_node_spacecraft = node.find('value')

    node_bursts = node_component.find('component')
    for node in node_bursts:
        if node.get('name') in ['burst1', 'burst2', 'burst3']:
            for property in node:
                if property.get('name') == 'passdirection':
                    value_node_passdir = property.find('value')

    if value_node_passdir.text == 'DESCENDING':
        passdirection = 'Desc'
    else:
        passdirection = 'Asc'

    attrdict = {'missionname': value_node_spacecraft.text, 'passdirection': passdirection}

    return attrdict


############################################################################


def get_number_of_bursts(inps_dict):
    """ calculates the number of bursts based on boundingBox and returns an adjusting factor for walltimes """
    from isceobj.Sensor.TOPS.Sentinel1 import Sentinel1

    system_path = os.getenv('PATH')
    sys.path.append(os.path.join(os.getenv('ISCE_STACK'), 'topsStack'))

    from stackSentinel import cmdLineParse as stack_cmd, get_dates
    try:
        #inpd = create_default_template(inps_dict)
        topsStack_template = pathObj.correct_for_isce_naming_convention(inps_dict)
        command_options = []
        for item in topsStack_template:
            if item in ['useGPU', 'rmFilter']:
                if topsStack_template[item] == 'True':
                    command_options = command_options + ['--' + item]
            elif not topsStack_template[item] is None:
                command_options = command_options + ['--' + item] + [topsStack_template[item]]

        inps = stack_cmd(command_options)
        dateList, reference_date, secondaryList, safe_dict = get_dates(inps)
        dirname = safe_dict[reference_date].safe_file

        if inps.swath_num is None:
            swaths = [1, 2, 3]
        else:
            swaths = [int(i) for i in inps.swath_num.split()]

        number_of_bursts = 0

        for swath in swaths:
            obj = Sentinel1()
            obj.configure()
            obj.safe = dirname.split()
            obj.swathNumber = swath
            obj.output = os.path.join(inps.work_dir, 'reference', 'IW{0}'.format(swath))
            obj.orbitFile = None
            obj.auxFile = None
            obj.orbitDir = inps.orbit_dirname
            obj.auxDir = inps.aux_dirname
            obj.polarization = inps.polarization
            if inps.bbox is not None:
                obj.regionOfInterest = [float(x) for x in inps.bbox.split()]

            os.environ['PATH'] = system_path
            try:
                obj.parse()
                number_of_bursts = number_of_bursts + obj.product.numberOfBursts
            except Exception as e:
                print(e)
    except:
        number_of_bursts = 1
    print('number of bursts: {}'.format(number_of_bursts))

    return number_of_bursts

############################################################################


def scale_walltime(number_of_memory_units, walltime_factor, c_walltime, s_walltime, extra_seconds=0, scheduler='SLURM'):
    """
    scales default walltime by number of bursts
    scaled_walltime = c_walltime + (number_of_memory_units * s_walltime)*extra_seconds
    """
    # s_walltime
    if not s_walltime == '0':
        try:
            s_time_split = time.strptime(s_walltime, '%H:%M:%S')
        except:
            s_time_split = time.strptime(s_walltime, '%H:%M')

        s_time_seconds = datetime.timedelta(hours=s_time_split.tm_hour,
                                            minutes=s_time_split.tm_min,
                                            seconds=s_time_split.tm_sec).total_seconds()
    else:
        s_time_seconds = 0

    #  c_walltime:
    if not c_walltime == '0':
        try:
            c_time_split = time.strptime(c_walltime, '%H:%M:%S')
        except:
            c_time_split = time.strptime(c_walltime, '%H:%M')

        c_time_seconds = datetime.timedelta(hours=c_time_split.tm_hour,
                                            minutes=c_time_split.tm_min,
                                            seconds=c_time_split.tm_sec).total_seconds()
    else:
        c_time_seconds = 0

    time_seconds = float(c_time_seconds) + (float(number_of_memory_units) * float(s_time_seconds)) * extra_seconds

    time_seconds *= walltime_factor

    min, sec = divmod(time_seconds, 60)
    hour, min = divmod(min, 60)

    if scheduler in ['LSF']:
        scaled_time = "%d:%02d" % (hour, min)
    else:
        scaled_time = "%d:%02d:%02d" % (hour, min, sec)

    return scaled_time

############################################################################


def scale_memory(number_of_memory_units, c_memory, s_memory):
    """
    scales default memory by number of bursts
    scaled_memory = c_memory + number_of_memory_units * s_memory
    """

    if not c_memory == 'all':
        scaled_memory = float(c_memory) + float(number_of_memory_units) * float(s_memory)
    else:
        scaled_memory = os.getenv('MAX_MEMORY_PER_NODE')

    return scaled_memory

############################################################################


def pause_seconds(wait_time):
    wait_parts = [int(s) for s in wait_time.split(':')]
    wait_seconds = (wait_parts[0] * 60 + wait_parts[1]) * 60

    return wait_seconds


############################################################################


def multiply_walltime(wall_time, factor):
    """ multiply walltime in HH:MM or HH:MM:SS format by factor """

    wall_time_parts = [int(s) for s in wall_time.split(':')]

    hours = wall_time_parts[0]
    minutes = wall_time_parts[1]

    try:
        seconds = wall_time_parts[2]
    except:
        seconds = 0

    seconds_total = seconds + minutes * 60 + hours * 3600
    seconds_new = seconds_total * factor

    hours = math.floor(seconds_new / 3600)
    minutes = math.floor((seconds_new - hours * 3600) / 60)
    seconds = math.floor((seconds_new - hours * 3600 - minutes * 60))
    new_wall_time = '{:02d}:{:02d}:{:02d}'.format(hours, minutes, seconds)

    if len(wall_time_parts) == 2:
        new_wall_time = '{:02d}:{:02d}'.format(hours, minutes)
    else:
        new_wall_time = '{:02d}:{:02d}:{:02d}'.format(hours, minutes, seconds)

    return new_wall_time

##########################################################################
def replace_walltime_in_job_file(file, new_wall_time):
    """ replaces the walltime from a SLURM job file """
    new_lines=[]
    with open(file) as fr:
        lines = fr.readlines()
        for line in lines:
            if '#SBATCH -t' in line:
                wall_time = line.split('-t')[1]
                wall_time = wall_time.strip()
                line = line.replace(wall_time,new_wall_time)
            new_lines.append(line)
    fr.close()

    with open(file, 'w') as job_file:
            job_file.writelines(new_lines)

    return

##########################################################################
def replace_queuename_in_job_file(file, new_queue_name):
    """ replaces the queuename in a SLURM job file """
    new_lines=[]
    with open(file) as fr:
        lines = fr.readlines()
        for line in lines:
            if '#SBATCH -p' in line:
                queue_name = line.split('-p')[1]
                queue_name = queue_name.strip()
                line = line.replace(queue_name,new_queue_name)
            new_lines.append(line)
    fr.close()

    with open(file, 'w') as job_file:
            job_file.writelines(new_lines)

    return


def walltime_to_seconds(wall_time_str):
    """Convert walltime string (HH:MM:SS, MM:SS, or D-HH:MM:SS) to total seconds."""
    s = wall_time_str.strip()
    days = 0
    if '-' in s and s.count('-') == 1:
        days_part, s = s.split('-', 1)
        try:
            days = int(days_part.strip())
        except ValueError:
            pass
    parts = [int(x) for x in s.split(':')]
    if len(parts) == 2:
        hours, minutes = 0, parts[0]
        seconds = parts[1]
    else:
        hours, minutes, seconds = parts[0], parts[1], parts[2]
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def get_queue_rerun_params(platform_name, queue_name):
    """
    Read queues.cfg and return MAX_WALLTIME and QUEUE_AT_MAX_WALLTIME for the given platform+queue.
    Returns dict with keys 'MAX_WALLTIME' (str, e.g. '02:00:00'), 'QUEUE_AT_MAX_WALLTIME' (str or 'n/a').
    """
    with open(queue_config_file, 'r') as f:
        lines = f.readlines()
    header = None
    for line in lines:
        if line.startswith('PLATFORM_NAME'):
            header = line.split()
            break
    if not header or 'MAX_WALLTIME' not in header or 'QUEUE_AT_MAX_WALLTIME' not in header:
        return {'MAX_WALLTIME': '48:00:00', 'QUEUE_AT_MAX_WALLTIME': 'n/a'}
    idx_plat = header.index('PLATFORM_NAME')
    idx_queue = header.index('QUEUENAME')
    idx_max_wt = header.index('MAX_WALLTIME')
    idx_queue_at = header.index('QUEUE_AT_MAX_WALLTIME')
    for line in lines:
        if line.startswith('#') or not line.strip():
            continue
        raw = line.strip()
        if '#' in raw:
            raw = raw[:raw.index('#')].strip()
        parts = raw.split()
        if len(parts) <= max(idx_max_wt, idx_queue_at):
            continue
        if parts[idx_plat] == platform_name and parts[idx_queue] == queue_name:
            return {'MAX_WALLTIME': parts[idx_max_wt], 'QUEUE_AT_MAX_WALLTIME': parts[idx_queue_at]}
    return {'MAX_WALLTIME': '48:00:00', 'QUEUE_AT_MAX_WALLTIME': 'n/a'}


def count_reruns_for_job(job_file_path):
    """
    Count how many times this job file has been rerun (from rerun.log).
    Used for switch_queue=after_N: switch only after the N-th timeout.
    """
    job_dir = os.path.dirname(os.path.abspath(job_file_path))
    job_basename = os.path.basename(job_file_path)
    rerun_log = os.path.join(job_dir, 'rerun.log')
    if not os.path.isfile(rerun_log):
        return 0
    count = 0
    with open(rerun_log, 'r') as f:
        for line in f:
            if job_basename in line:
                count += 1
    return count


def extract_step_name_from_job_file(job_file_path):
    """
    Extract step name for job_defaults lookup from a job file path.
    e.g. run_08_miaplpy_invert_network_0.job -> miaplpy_invert_network
    """
    basename = os.path.basename(job_file_path).replace('.job', '')
    if re.match(r'^run_\d{2}_(.+)_\d+$', basename):
        return re.match(r'^run_\d{2}_(.+)_\d+$', basename).group(1)
    # Fallback: remove leading run_XX_ and trailing _N
    parts = basename.split('_')
    if len(parts) >= 3 and parts[0] == 'run' and parts[1].isdigit():
        step = '_'.join(parts[2:])
        if step.split('_')[-1].isdigit():
            step = '_'.join(step.split('_')[:-1])
        return step
    return basename


def compute_rerun_walltime_and_queue(job_file_path, config_file='job_defaults.cfg'):
    """
    Compute new walltime and optionally new queue for a timeout rerun using job defaults and queues.cfg.
    Returns (new_walltime_str, new_queue_or_None). Caller should replace_walltime_in_job_file and, if
    new_queue_or_None is not None, replace_queuename_in_job_file.
    """
    config = get_config_defaults(config_file=config_file)
    run_file = re.match(r'^(run_\d{2}_.+)_\d+$', os.path.basename(job_file_path).replace('.job', ''))
    if run_file:
        step_name = memory_units.job_defaults_row_name(os.path.dirname(job_file_path), run_file.group(1), config)
    else:
        step_name = extract_step_name_from_job_file(job_file_path)
    if step_name not in config.sections():
        step_name = 'default'
    rerun_factor = float(config[step_name].get('rerun_walltime_factor', '1.2'))
    switch_raw = config[step_name].get('switch_queue', 'no').strip().lower()
    rerun_count = count_reruns_for_job(job_file_path)
    if switch_raw == 'yes':
        switch_yes = True
    elif re.fullmatch(r'after_\d+', switch_raw):
        switch_yes = rerun_count >= int(switch_raw.split('_')[1]) - 1
    else:
        switch_yes = False
    factor_switch_str = config[step_name].get('rerun_walltime_factor_switch', 'n/a').strip().lower()
    if factor_switch_str in ('n/a', 'na', ''):
        factor_switch = rerun_factor
    else:
        try:
            factor_switch = float(factor_switch_str)
        except ValueError:
            factor_switch = rerun_factor

    current_walltime = extract_walltime_from_job_file(job_file_path)
    current_queue = extract_queuename_from_job_file(job_file_path)
    platform_name = os.environ.get('PLATFORM_NAME', 'stampede3')
    queue_params = get_queue_rerun_params(platform_name, current_queue)
    max_wt_seconds = walltime_to_seconds(queue_params['MAX_WALLTIME'])
    new_walltime = multiply_walltime(current_walltime, factor=rerun_factor)
    new_wt_seconds = walltime_to_seconds(new_walltime)

    new_queue = None
    if new_wt_seconds > max_wt_seconds:
        if switch_yes and queue_params['QUEUE_AT_MAX_WALLTIME'].lower() not in ('n/a', 'na', ''):
            new_walltime = multiply_walltime(current_walltime, factor=factor_switch)
            new_queue = queue_params['QUEUE_AT_MAX_WALLTIME']
        else:
            # Cap at MAX_WALLTIME (convert back to HH:MM:SS)
            h = max_wt_seconds // 3600
            m = (max_wt_seconds % 3600) // 60
            s = max_wt_seconds % 60
            new_walltime = '{:02d}:{:02d}:{:02d}'.format(h, m, s)
    return (new_walltime, new_queue)


##########################################################################

def log_excluded_date(log_path, date, reason, detail=''):
    """Append 'YYYYMMDD  REASON  DETAIL' to log_path unless the date is already listed."""
    if os.path.isfile(log_path):
        with open(log_path) as f:
            if any(line.startswith(date + ' ') for line in f):
                return
    with open(log_path, 'a') as f:
        f.write('{}  {:<17} {}'.format(date, reason, detail).rstrip() + '\n')


def infer_missing_iw_from_error_file(error_file):
    """Parse IW1/IW2/IW3 from geo2rdr FileNotFoundError paths in a *.e file."""
    import re
    if not os.path.isfile(error_file):
        return None
    with open(error_file) as f:
        text = f.read()
    match = re.search(r'/IW([123])\.xml', text)
    if match:
        return 'IW{}'.format(match.group(1))
    return None


def run_remove_date_from_run_files(run_files_dir, date, start_run_file):
    """ removes dates from run_files """
    import re
    run_files = []
    for path in glob.glob(run_files_dir + '/run_[0-9][0-9]_*'):
        base = os.path.basename(path)
        if base.endswith('.job') or base.endswith('.o') or base.endswith('.e'):
            continue
        if base.endswith('.time_log') or 'error_matches' in base:
            continue
        if re.search(r'run_[0-9][0-9]_.*_[0-9]{8}_', base):
            continue
        run_files.append(path)
    run_files = natsorted(run_files)

    # remove run_files with index < start_run_file
    for i in range(1, start_run_file):
        string = 'run_' + str(i).zfill(2)
        run_files = [item for item in run_files if string not in item]

    for run_file in run_files:
       with open(run_file) as f:
            if date in f.read():
               with open(run_file) as f:
                   lines = f.readlines()
                   new_lines=[]
                   for line in lines:
                       if date not in line:
                           new_lines.append(line)
                   f.close()

                   with open(run_file, 'w') as f:
                           f.writelines(new_lines)

                   if os.path.getsize(run_file) == 0:  # remove zero-size files FA 6/21: It would be cleaner to change the long run_file and recreate jobfiles
                         os.remove(run_file)
                         os.remove(run_file + '.job')

    return

############################################################################


def sum_time(time_str_list):
    """ sum time in D-HH:MM or D-HH:MM:SS format """
    if time_str_list:
        seconds_sum = 0
        for item in time_str_list:
            item_parts = item.split(':')

            try:
                days, hours = item_parts[0].split('-')
                hours = int(days) * 24 + int(hours)
            except:
                hours = int(item_parts[0])

            minutes = int(item_parts[1])

            try:
                seconds = int(item_parts[2])
            except:
                seconds = 0

            seconds_total = seconds + minutes * 60 + hours * 3600
            seconds_sum = seconds_sum + seconds_total

        hours = math.floor(seconds_sum / 3600)
        minutes = math.floor((seconds_sum - hours * 3600) / 60)
        seconds = math.floor((seconds_sum - hours * 3600 - minutes * 60))

        if len(item_parts) == 2:
            new_time_str = '{:02d}:{:02d}'.format(hours, minutes)
        else:
            new_time_str = '{:02d}:{:02d}:{:02d}'.format(hours, minutes, seconds)
    else:
        new_time_str = '00:00:00'

    return new_time_str

############################################################################


def set_permission_dask_files(directory):
    workers = glob.glob(directory + '/worker*')
    workers_out = glob.glob(directory + '/worker*o')
    workers_err = glob.glob(directory + '/worker*e')
    workers = np.setdiff1d(workers, workers_err)
    workers = np.setdiff1d(workers, workers_out)
    if not len(workers) == 0:
        os.system('chmod -R 0755 {}'.format(workers))

    return


###############################################
def generate_intersects_string(dataset_template, delta_lat=0.0, delta_lon=0.0):
    """intersectsWith polygon string of minsar.aoi (stripmap sensors without it: stripmapStack.boundingBox)"""
    options = dataset_template.get_options()
    value, key = resolve_minsar_aoi(options)
    if value is not None:
        if is_sentinel1_tops(options) and tops_subswath_list(options) is not None:
            south, north, west, east = tops_processing_snwe(options)
            value, key = f'{south}:{north},{west}:{east}', f"{key} and topsStack.subswath {options['topsStack.subswath']}"
        print(f"Creating intersectsWith string using {key}: {value}")
        return convert_subset_lalo_to_intersects_string(value, delta_lat, delta_lon)

    bbox = options.get('stripmapStack.boundingBox')
    if options.get('acquisition_mode', 'tops') != 'stripmap' or is_alos2_template(options) or bbox in (None, 'None', 'auto', ''):
        raise ValueError('no area: set minsar.aoi')
    print("Creating intersectsWith string using stripmapStack.boundingBox: ", bbox)
    return convert_bounding_box_to_intersects_string(bbox, delta_lat, delta_lon)

###############################################
def convert_subset_lalo_to_intersects_string(subset_lalo, delta_lat=0.0, delta_lon=0.0):
    """ Converts S:N,W:E (e.g., "2.7:2.8,125.3:125.4") to an intersectsWith polygon string, rounded outward to 0.001 deg."""
    south, north, west, east = parse_subset_lalo(subset_lalo)
    min_lat = math.floor(round((south - delta_lat) * 1000, 6)) / 1000
    max_lat = math.ceil(round((north + delta_lat) * 1000, 6)) / 1000
    min_lon = math.floor(round((west - delta_lon) * 1000, 6)) / 1000
    max_lon = math.ceil(round((east + delta_lon) * 1000, 6)) / 1000

    return '--intersectsWith=\'Polygon(({0} {1}, {2} {1}, {2} {3}, {0} {3}, {0} {1}))\''.format(min_lon, min_lat, max_lon, max_lat)

###############################################
def convert_bounding_box_to_intersects_string(string_bbox, delta_lat, delta_lon=None):
   """ Converts a topsStack.boundingBox string  (e.g., 2.5 3.1 124.0 127.0) to an intersectsWith polygon string."""
   # removing double whitespaces, FA 10/21: should be done where *template input is examined
   if delta_lon is None:
       delta_lon = delta_lat * 0.2

   string_bbox =  ' '.join(string_bbox.split())
   bbox_list = string_bbox.split(' ')

   bbox_list[0] = bbox_list[0].replace("\'", '')   # this does ["'-8.75", '-7.8', '115.0', "115.7'"] (needed for run_operations.py, run_operations
   bbox_list[1] = bbox_list[1].replace("\'", '')   # -->       ['-8.75',  '-7.8', '115.0', '115.7']  (should be modified so that this is not needed)
   bbox_list[2] = bbox_list[2].replace("\'", '')
   bbox_list[3] = bbox_list[3].replace("\'", '')

   #delta_lon = delta_lat * 0.2
   min_lat = float(bbox_list[0]) - delta_lat
   max_lat = float(bbox_list[1]) + delta_lat
   min_lon = float(bbox_list[2]) - delta_lon
   max_lon = float(bbox_list[3]) + delta_lon

   intersects_string = '--intersectsWith=\'Polygon(({:.2f} {:.2f}, {:.2f} {:.2f}, {:.2f} {:.2f}, {:.2f} {:.2f}, ' \
          '{:.2f} {:.2f}))\''.format(min_lon, min_lat, min_lon, max_lat, max_lon, max_lat, max_lon, min_lat, min_lon, min_lat)

   return intersects_string

###############################################
def point_str_to_bbox(point_str, delta=0.001):
    # Strip whitespace and split by space
    lon_str, lat_str = point_str.strip().split()
    lon = float(lon_str)
    lat = float(lat_str)

    # Compute bounding box coordinates: Lower-left,  lower-right, upper-left, frst point
    p1 = f"{lon - delta} {lat - delta}"
    p2 = f"{lon + delta} {lat - delta}"
    p3 = f"{lon + delta} {lat + delta}"
    p4 = f"{lon - delta} {lat + delta}"
    p5 = p1

    return [p1, p2, p3, p4, p5]

###############################################
def convert_intersects_string_to_extent_string(intersects_string):
    """ Converts a intersectsWith string  to an extent string."""

    # FA 12/2024. For Polygon we use (( )) and for Point ( ). Unclear why. I may want to allow for both.
    match_polygon = re.search(r"polygon\(\((.*?)\)\)", intersects_string, re.IGNORECASE)
    match_point = re.search(r"point\((.*?)\)", intersects_string, re.IGNORECASE)

    if match_polygon:
        polygon_str = match_polygon.group(1)
        bbox_list = polygon_str.split(',')
    elif match_point:
        point_str = match_point.group(1)
        bbox_list = point_str_to_bbox(point_str, delta=0.001)
    else:
        polygon_str = None

    lon_list = []
    lat_list = []
    for bbox in bbox_list:
        lon, lat = map(float, bbox.split())
        lon_list.append(lon)
        lat_list.append(lat)
    lon_list.sort()
    lat_list.sort()

    extent_list = [lon_list[0], lat_list[0], lon_list [-1], lat_list[-1]]
    extent_str = ' '.join(map(str, extent_list))

    return extent_str, extent_list

###############################################
def get_data_footprint_from_geom_file(geom_file):
    """ extracts data_footprint from lat/lon in geometry file
        Parameters: footprint_corners - list of (lat, lon) tuples, must be ordered and closed (first == last)
        Returns:    polygon_str        - str, WKT format POLYGON
                    corners_str        - str for file name S0081W09112_S0081W09130_S0100W09130_S0100W09112
     """

    lat_data = readfile.read(geom_file, datasetName='latitude')[0]
    lon_data = readfile.read(geom_file, datasetName='longitude')[0]

    # set pixels with invalid value or zero to nan
    lat_data[np.abs(lat_data) == 90] = np.nan
    lat_data[lat_data == 0] = np.nan
    lon_data[lon_data == 0] = np.nan

    # Get the four corners of the latitude and longitude arrays
    footprint_corners = [
        (lat_data[0, 0], lon_data[0, 0]),           # top-left
        (lat_data[0, -1], lon_data[0, -1]),         # top-right
        (lat_data[-1, -1], lon_data[-1, -1]),       # bottom-right
        (lat_data[-1, 0], lon_data[-1, 0]),         # bottom-left
        (lat_data[0, 0], lon_data[0, 0])            # close the polygon
    ]
    polygon_str = corners_to_wkt_polygon(footprint_corners)
    corners_str = polygon_corners_string(polygon_str)

    return polygon_str, corners_str

###############################################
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


