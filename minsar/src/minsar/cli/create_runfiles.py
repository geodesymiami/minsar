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
from minsar.job_submission import JOB_SUBMIT
from minsar.objects.unpack_sensors import Sensors

pathObj = PathFind()

STACK_OPTIONS_FILE = 'stackSentinel_options.txt'

###########################################################################################
def write_memory_units_file(inps, job_obj):
    """Write memory_units.txt (bursts or burst equivalents, looks, units per grid) for Sentinel-1 and ALOS-2 stacks."""
    if putils.is_alos2_template(inps.template):
        entries = memory_units.alos2_memory_units(inps.work_dir)
    elif inps.prefix == 'tops':
        bursts = job_obj.num_memory_units or putils.get_number_of_bursts(inps)
        entries = memory_units.sentinel1_memory_units(bursts, inps.template['topsStack.rangeLooks'], inps.template['topsStack.azimuthLooks'])
    else:
        return
    print('memory units:', memory_units.write_memory_units(inps.work_dir, entries))


def exit_if_no_safe_files(slc_dir):
    """Exit if slc_dir (a directory, or a file listing SAFE files) has no Sentinel-1 products for stackSentinel.py."""
    if os.path.isfile(slc_dir):
        return
    if not any(glob.glob(os.path.join(slc_dir, 'S1*_IW_SLC*' + suffix)) for suffix in ('zip', 'SAFE')):
        print(f"No SAFE files found in {os.path.abspath(slc_dir)}", file=sys.stderr)
        sys.exit(1)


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

    if inps.reference_date and inps.prefix == 'tops':
        inps.template['topsStack.referenceDate'] = inps.reference_date

    inps.Stack_template = pathObj.correct_for_isce_naming_convention(inps)
    if inps.print_stack_options:
        print(stack_options_signature(inps.Stack_template))
        return None

    # before run_files and configs are removed
    if inps.prefix == 'tops':
        exit_if_no_safe_files(inps.template['topsStack.slcDir'])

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
