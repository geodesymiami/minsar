#!/usr/bin/env python3
########################
# Author: Falk Amelung
#######################

import os
import sys
import argparse
import shutil
from minsar.objects import message_rsmas
from minsar.job_submission import JOB_SUBMIT
from minsar.utils.dolphin_he5_utils import add_mask_arguments


def _positive_int(string):
    """argparse type: integer >= 1."""
    value = int(string)
    if value < 1:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return value


############################################################
EXAMPLE = """Examples:
    create_ingest_insarmaps_jobfile.py mintpy
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference
    create_ingest_insarmaps_jobfile.py S1_IW1_128_20180303_XXXXXXXX__S00878_S00791_W091201_W091113.he5
    create_ingest_insarmaps_jobfile.py hvGalapagosSenD128/mintpy --ref-lalo -0.81,-91.190
    create_ingest_insarmaps_jobfile.py hvGalapagosSenD128/miaplpy/network_single_reference
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --dataset geo
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --dataset PS
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --dataset filt*DS
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --dataset PS,DS
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --dataset PS,DS,filt*DS
    
    # Additional examples with SLURM options:
    create_ingest_insarmaps_jobfile.py miaplpy_SN_201606_201608/network_single_reference --dataset PS --queue skx --walltime 0:45
    
    create_ingest_insarmaps_jobfile.py mintpy --step 1
    create_ingest_insarmaps_jobfile.py mintpy --step 2
    create_ingest_insarmaps_jobfile.py mintpy --dataset geo --suffix thermal
    create_ingest_insarmaps_jobfile.py miaplpy/network_single_reference --suffix auto
    create_ingest_insarmaps_jobfile.py mintpy --mask-thresh 0.85 --overwrite
    create_ingest_insarmaps_jobfile.py miaplpy/network_delaunay_4 --subset-lalo 39.82:40.18,-122.882:-122.48
    create_ingest_insarmaps_jobfile.py timeseries/S1_….he5 -m tc --vmin 0.7
"""
###########################################################################################
def create_parser():
    synopsis = 'Create jobfile for ingestion into insarmaps (hosts from INSARMAPSHOST_RECENTDATA / INSARMAPSHOST_OLDDATA or --insarmapshost)'
    epilog = EXAMPLE
    parser = argparse.ArgumentParser(description=synopsis, epilog=epilog, formatter_class=argparse.RawTextHelpFormatter)
    
    # Positional argument
    parser.add_argument('input_path', nargs=1, help='Directory with hdf5eos file or path to specific .he5 file.\n')
    
    # Options from ingest_insarmaps.bash
    parser.add_argument('--ref-lalo', dest='ref_lalo', nargs='+', 
                        help='Reference point (lat,lon or lat lon)')
    parser.add_argument('--dataset', dest='dataset', type=str,
                        default='geo', 
                        help='Dataset to upload (default: %(default)s). Options: {PS,DS,filtDS,filt*DS,geo} or comma-separated {PS,DS,filt*DS}. '
                             'Use comma-separated values to ingest multiple types: --dataset PS,DS or --dataset PS,DS,filt*DS')
    parser.add_argument('--suffix', metavar='TAG', default=None, help='Tag appended to .he5/.csv basename before extension (passed to ingest_insarmaps.bash). Use auto to derive from miaplpy.timeseries.minTempCoh in ../miaplpyApp.cfg (0.85 -> coh085).')
    parser.add_argument('--insarmapshost', dest='insarmaps_host', metavar='HOST', default=None,
                        help='Override INSARMAPSHOST_RECENTDATA / INSARMAPSHOST_OLDDATA (passed to ingest_insarmaps.bash)')
    parser.add_argument('--debug', dest='debug', action='store_true',
                        help='Enable debug mode (set -x)')
    parser.add_argument('--quiet-summary', dest='quiet_summary', action='store_true',
                        help='pass --quiet-summary to ingest_insarmaps.bash')
    parser.add_argument('--num-workers', dest='num_workers', type=_positive_int, default=None, metavar='N',
                        help='HDFEOS_NUM_WORKERS for insarmaps_ingester.py, not needed any more (default: env '
                             'HDFEOS_NUM_WORKERS or 1)')
    parser.add_argument('--mbtiles-num-workers', dest='mbtiles_num_workers', type=_positive_int, default=None, metavar='N',
                        help='MBTILES_NUM_WORKERS for json_mbtiles2insarmaps (default: env MBTILES_NUM_WORKERS or 6)')

    step_group = parser.add_mutually_exclusive_group()
    step_group.add_argument('--hdfeos5_2json_mbtiles', dest='ingest_step', action='store_const', const='step1',
                            help='Job runs only HDFEOS5→JSON/mbtiles (ingest_insarmaps.bash --hdfeos5_2json_mbtiles)')
    step_group.add_argument('--json_mbtiles2insarmaps', dest='ingest_step', action='store_const', const='step2',
                            help='Job runs only insarmaps upload; requires prior step 1')
    step_group.add_argument('--step', dest='ingest_step_arg', type=int, choices=[1, 2], default=None, metavar='N',
                            help='Job runs only step N (ingest_insarmaps.bash --step N): 1=HDFEOS5→JSON/mbtiles, 2=insarmaps')
    add_mask_arguments(parser)
    parser.add_argument('--mask-thresh', dest='mask_thresh', type=float, default=None, help='Alias for -m tc --vmin (passed to ingest_insarmaps.bash)')
    parser.add_argument('--overwrite', dest='overwrite', action='store_true', help='Replace input .he5 when remasking (ingest_insarmaps.bash)')
    parser.add_argument('--subset-lalo', dest='subset_lalo', metavar='S:N,W:E', default=None, help='Crop each .he5 before ingest (passed to ingest_insarmaps.bash)')

    # SLURM job options (from create_insarmaps_jobfile.py)
    parser.add_argument("--queue", dest="queue", metavar="QUEUE", 
                        default=os.getenv('QUEUENAME'), 
                        help="Name of queue to submit job to")
    parser.add_argument('--walltime', dest='wall_time', metavar="WALLTIME (HH:MM)", 
                        default=None, 
                        help='job walltime (default: from job_defaults.cfg)')
    parser.add_argument('--submit', dest='submit', action='store_true',
                        help='Run via run_workflow.bash after creating the jobfile (foreground).')
   
    inps = parser.parse_args()
    return inps


def find_run_workflow_bash():
    """Resolve run_workflow.bash from PATH or RSMASINSAR_HOME/MINSAR_HOME."""
    path = shutil.which('run_workflow.bash')
    if path:
        return os.path.abspath(path)
    for env in ('RSMASINSAR_HOME', 'MINSAR_HOME'):
        base = os.environ.get(env)
        if base:
            p = os.path.join(base, 'minsar', 'bin', 'run_workflow.bash')
            if os.path.isfile(p):
                return os.path.abspath(p)
    return None

def main(iargs=None):
    
    inps = create_parser()
    inps.work_dir = os.getcwd()

    input_arguments = sys.argv[1::]
    message_rsmas.log(inps.work_dir, os.path.basename(__file__) + ' ' + ' '.join(input_arguments))

    # Set default values for JOB_SUBMIT
    inps.num_data = 1
    
    job_obj = JOB_SUBMIT(inps)

    job_name = f"ingest_insarmaps"
    job_file_name = job_name
    
    command_parts = ['ingest_insarmaps.bash', inps.input_path[0]]
    
    # Add optional arguments
    if inps.ref_lalo:
        command_parts.append('--ref-lalo')
        if len(inps.ref_lalo) == 1:
            # Single argument like "lat,lon"
            command_parts.append(inps.ref_lalo[0])
        else:
            # Two arguments like lat lon
            command_parts.extend(inps.ref_lalo[:2])
    
    if inps.dataset:
        command_parts.extend(['--dataset', inps.dataset])

    if inps.suffix:
        command_parts.extend(['--suffix', inps.suffix])

    if inps.insarmaps_host:
        command_parts.extend(['--insarmapshost', inps.insarmaps_host])
    
    if inps.debug:
        command_parts.append('--debug')
    if inps.quiet_summary:
        command_parts.append('--quiet-summary')

    if inps.num_workers is not None:
        command_parts.extend(['--num-workers', str(inps.num_workers)])
    if inps.mbtiles_num_workers is not None:
        command_parts.extend(['--mbtiles-num-workers', str(inps.mbtiles_num_workers)])

    if inps.mask_thresh is not None:
        command_parts.extend(['--mask-thresh', str(inps.mask_thresh)])
    elif inps.mask_source != 'recommended' or inps.vmin is not None or inps.vmin_sim is not None:
        command_parts.extend(['-m', inps.mask_source])
        if inps.vmin is not None:
            command_parts.extend(['--vmin', str(inps.vmin)])
        if inps.vmin_sim is not None:
            command_parts.extend(['--vmin-sim', str(inps.vmin_sim)])
    if inps.overwrite:
        command_parts.append('--overwrite')
    if inps.subset_lalo:
        command_parts.extend(['--subset-lalo', inps.subset_lalo])

    if getattr(inps, 'ingest_step', None) == 'step1':
        command_parts.append('--hdfeos5_2json_mbtiles')
    elif getattr(inps, 'ingest_step', None) == 'step2':
        command_parts.append('--json_mbtiles2insarmaps')
    elif getattr(inps, 'ingest_step_arg', None) == 1:
        command_parts.extend(['--step', '1'])
    elif getattr(inps, 'ingest_step_arg', None) == 2:
        command_parts.extend(['--step', '2'])
    
    final_command = [' '.join(command_parts)]
    
    # Create the jobfile
    job_obj.submit_script(job_name, job_file_name, final_command, writeOnly='True')
    job_file_path = os.path.join(inps.work_dir, job_file_name + '.job')
    job_file_abs = os.path.abspath(job_file_path)
    print('jobfile created: ', job_file_name + '.job')
    
    if inps.submit:
        run_workflow_bash = find_run_workflow_bash()
        if not run_workflow_bash:
            print('Error: run_workflow.bash not found in PATH or RSMASINSAR_HOME/MINSAR_HOME.', file=sys.stderr)
            return 1
        print('Running..... run_workflow.bash --jobfile', os.path.basename(job_file_abs))
        argv = ['bash', run_workflow_bash, '--jobfile', job_file_abs]
        os.execv('/bin/bash', argv)

    return None

###########################################################################################

if __name__ == "__main__":
    main()


