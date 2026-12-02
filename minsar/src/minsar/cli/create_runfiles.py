#!/usr/bin/env python3
########################
# Author: Sara Mirzaee
#######################

import os
import sys
import glob
import time
import shutil
import subprocess
from minsar.objects import message_rsmas
from minsar.objects.auto_defaults import PathFind
from minsar.utils.stack_run import CreateRun, stack_options_signature
import minsar.utils.process_utilities as putils
from minsar.utils import memory_units
from minsar.utils.sar_platform import search_key
from minsar.job_submission import JOB_SUBMIT
from minsar.objects.unpack_sensors import Sensors

pathObj = PathFind()

STACK_OPTIONS_FILE = 'stackSentinel_options.txt'

###############################################
def convert_subset_lalo_to_boundingBox_string(subset_lalo, delta_lat, delta_lon):
    """ Converts a subset.lalo string in SNEW format (e.g. "2.7:2.8,125.3:125.4") to a boundingBox string."""

    lat_string = subset_lalo.split(',')[0]
    lon_string = subset_lalo.split(',')[1]

    min_lat = float(lat_string.split(':')[0]) - delta_lat
    max_lat = float(lat_string.split(':')[1]) + delta_lat
    min_lon = float(lon_string.split(':')[0]) - delta_lon
    max_lon = float(lon_string.split(':')[1]) + delta_lon

    boundingBox_string = '{:.2f} {:.2f} {:.2f} {:.2f}'.format(min_lat, max_lat, min_lon, max_lon)

    return boundingBox_string

###############################################
def convert_intersectsWith_string_to_boundingBox_string(intersectsWith_str, delta_lat, delta_lon):
    """ converts polygon string of the form:
        POLYGON((-86.581 12.3995,-86.4958 12.3995,-86.4958 12.454,-86.581 12.454,-86.581 12.3995))
        48.1153435942954,32.48224314182711,0 48.1460783620229,32.49847964019297,0 48.1153435942954,32.48224314182711,0
           same functions convert_bbox.py, should move into utilities
    """
    longs = []
    lats = []

    if "POLYGON" in intersectsWith_str:
        modified_str = intersectsWith_str.removeprefix('POLYGON((')
        modified_str = modified_str.removesuffix('))')

        points = modified_str.split(',')

        # Split each coordinate point to get longitude and latitude
        for point in points:
            long, lat = point.split()
            longs.append(float(long))
            lats.append(float(lat))
    else:
        points = intersectsWith_str.split(' ')
        for point in points:
            long, lat, z = point.split(',')
            longs.append(float(long))
            lats.append(float(lat))

    min_lat = min(lats)
    max_lat = max(lats)
    min_lon = min(longs)
    max_lon = max(longs)

    min_lat = round(min_lat,3)
    max_lat = round(max_lat,3)
    min_lon = round(min_lon,3)
    max_lon = round(max_lon,3)

    min_lat_bbox = round(min_lat - delta_lat,1)
    max_lat_bbox = round(max_lat + delta_lat,1)
    min_lon_bbox = round(min_lon - delta_lon,1)
    max_lon_bbox = round(max_lon + delta_lon,1)

    bbox_str = str(min_lat_bbox) + ' ' + str(max_lat_bbox) + ' ' + str(min_lon_bbox) + ' ' + str(max_lon_bbox)
    subset_str = str(min_lat) + ':' + str(max_lat) + ',' + str(min_lon) + ':' + str(max_lon)

    tops_stack_bbox_str = 'topsStack.boundingBox                = ' + bbox_str

    mintpy_subset_str  = 'mintpy.subset.lalo                   = ' + subset_str + '    #[S:N,W:E / no], auto for no'
    miaplpy_subset_str = 'miaplpy.subset.lalo                  = ' + subset_str + '    #[S:N,W:E / no], auto for no'

    #print("Desired strings: ")
    #print(tops_stack_bbox_str)
    #print(mintpy_subset_str)
    #print(miaplpy_subset_str)
    return bbox_str
###########################################################################################
def get_bbox_from_template(inps, delta_lat, delta_lon):
    """generates boundingBox string from mintpy.subset.lalo, miaplpy.subset.lalo or intersectsWith POLYGON string"""

    if 'mintpy.subset.lalo' in inps.template.keys():
        print(f"Creating topsStack.boundingBox using mintpy.subset.lalo={inps.template['mintpy.subset.lalo']} (with delta_lat, delta_lon: {delta_lat}, {delta_lon}) ")
        boundingBox_string = convert_subset_lalo_to_boundingBox_string(inps.template['mintpy.subset.lalo'], delta_lat, delta_lon)
    elif 'miaplpy.subset.lalo' in inps.template.keys():
        print(f"Creating topsStack.boundingBox using miaplpy.subset.lalo={inps.template['miaplpy.subset.lalo']} (with delta_lat, delta_lon: {delta_lat}, {delta_lon})")
        boundingBox_string = convert_subset_lalo_to_boundingBox_string(inps.template['miaplpy.subset.lalo'], delta_lat, delta_lon)
    else:
        intersects_key = search_key(inps.template, 'intersectsWith')
        print(f"Creating topsStack.boundingBox using {intersects_key}={inps.template[intersects_key]} (with delta_lat, delta_lon: {delta_lat}, {delta_lon})")
        boundingBox_string = convert_intersectsWith_string_to_boundingBox_string(inps.template[intersects_key], delta_lat, delta_lon)

    return boundingBox_string

###########################################################################################
def write_memory_units_file(inps, job_obj):
    """Write memory_units.txt (bursts or burst equivalents, looks, units per grid) for Sentinel-1 and ALOS-2 stacks."""
    if putils.is_alos2_template(inps.template):
        entries = memory_units.alos2_memory_units(inps.work_dir)
    elif inps.prefix == 'tops':
        if not job_obj.num_memory_units:
            job_obj.num_memory_units = putils.get_number_of_bursts(inps)
        entries = memory_units.sentinel1_memory_units(job_obj.num_memory_units, inps.template['topsStack.rangeLooks'], inps.template['topsStack.azimuthLooks'])
    else:
        return
    print('memory units:', memory_units.write_memory_units(inps.work_dir, entries))


def main(iargs=None):
    inps = putils.cmd_line_parse(iargs, script='create_runfiles')

    if not iargs is None:
        input_arguments = iargs
    else:
        input_arguments = sys.argv[1::]

    if not inps.print_stack_options:
        message_rsmas.log(inps.work_dir, os.path.basename(__file__) + ' ' + ' '.join(input_arguments))

    os.chdir(inps.work_dir)

    # for further processing set inps.template['topsStack.demDir']
    dem_key = inps.prefix + 'Stack.demDir'
    dem_value = inps.template.get(dem_key)
    if putils.is_alos2_template(inps.template):
        dem_value = putils.stack_option(inps.template, 'demDir')
        dem_key = 'alos2Stack.demDir'
    if dem_value in (None, 'None', 'auto'):
       dem_dir = 'DEM'
    else:
       dem_dir = dem_value

    wgs84_list = glob.glob(os.path.join(dem_dir, '*.wgs84'))
    if wgs84_list:
         dem_file = wgs84_list[0]
    else:
         dem_list = sorted(glob.glob(os.path.join(dem_dir, '*.dem')))     # main .dem before *_orig.dem
         if dem_list:
             dem_file = dem_list[0]
         else:
             print(f"No DEM file found in {dem_dir}", file=sys.stderr)
             sys.exit(1)
    inps.template[dem_key] = dem_file

    # set inps.template['topsStack.boundingBox'] as needed (FA 1/2026: I don't understand what this does)
    if 'topsStack.boundingBox' in inps.template:
        if inps.template['topsStack.boundingBox'] == 'None':
            inps.template['topsStack.boundingBox'] = get_bbox_from_template(inps, delta_lat=0.0, delta_lon=3)
            print('New topsStack.boundingBox using delta_lat=0.0: ',inps.template['topsStack.boundingBox'])

    if inps.reference_date and inps.prefix == 'tops':
        inps.template['topsStack.referenceDate'] = inps.reference_date

    inps.Stack_template = pathObj.correct_for_isce_naming_convention(inps)
    if inps.print_stack_options:
        print(stack_options_signature(inps.Stack_template))
        return None

    # make run file:
    run_files_dirname = "run_files"
    config_dirnane = "configs"

    run_dir = os.path.join(inps.work_dir, run_files_dirname)
    config_dir = os.path.join(inps.work_dir, config_dirnane)

    for directory in [run_dir, config_dir]:
        if os.path.exists(directory):
            shutil.rmtree(directory)

    if inps.ignore_stack and os.path.exists(inps.work_dir + '/coreg_secondarys'):
            shutil.rmtree(inps.work_dir + '/tmp_coreg_secondarys', ignore_errors=True)
            shutil.move(inps.work_dir + '/coreg_secondarys', inps.work_dir + '/tmp_coreg_secondarys' ) 

    inps.num_data = 1
    inps.out_dir = run_dir
    job_obj = JOB_SUBMIT(inps)
    runObj = CreateRun(inps)
    runObj.run_stack_workflow()

    if inps.ignore_stack and os.path.exists(inps.work_dir + '/tmp_coreg_secondarys'):
            shutil.move(inps.work_dir + '/tmp_coreg_secondarys', inps.work_dir + '/coreg_secondarys' ) 

    # step number differs between a new stack, a stack update and the coregistration methods
    for valid_region_file in glob.glob(run_dir + '/run_[0-9][0-9]_extract_stack_valid_region'):
        with open(valid_region_file, 'r') as f:
            line = f.readlines()
        with open(valid_region_file, 'w') as f:
            f.writelines(['rm -rf ./stack; '] + line )

    if inps.prefix == 'tops':
        with open(os.path.join(inps.work_dir, STACK_OPTIONS_FILE), 'w') as f:
            f.write(stack_options_signature(inps.Stack_template) + '\n')

    run_file_list = putils.make_run_list(inps.work_dir)
    with open(inps.work_dir + '/run_files_list', 'w') as run_file:
        for item in run_file_list:
            run_file.writelines(item + '\n')

    if run_file_list:
        write_memory_units_file(inps, job_obj)

    if inps.prefix == 'tops':
        # check for orbits
        orbit_dir = os.getenv('SENTINEL_ORBITS')
        local_orbit = os.path.join(inps.work_dir, 'orbits')
        precise_orbits_in_local = glob.glob(local_orbit + '/*/*POEORB*')
        if len(precise_orbits_in_local) > 0:
            for orbit_file in precise_orbits_in_local:
                os.system('cp {} {}'.format(orbit_file, orbit_dir))

    # Writing job files
    if inps.write_jobs:
        for item in run_file_list:
            job_obj.write_batch_jobs(batch_file=item)

        if inps.template['processingMethod'] != 'smallbaseline':
            job_name = 'miaplpy_wrapper'
            job_file_name = job_name
            command = ['miaplpyApp.py', inps.custom_template_file, '--dir', 'miaplpy']
            job_obj.submit_script(job_name, job_file_name, command, writeOnly='True')

    return None


def get_size(start_path='.'):
    total_size = 0
    for dirpath, dirnames, filenames in os.walk(start_path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            total_size += os.path.getsize(fp)
    return total_size


###########################################################################################


if __name__ == "__main__":
    main()
