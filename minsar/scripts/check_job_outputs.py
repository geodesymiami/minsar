#!/usr/bin/env python3
########################
# Authors: Sara Mirzaee, Falk Amelung
#######################
import argparse
import re
import os
from minsar.job_submission import check_words_in_file
import minsar.utils.process_utilities as putils
import numpy as np
import shutil
import glob
from pathlib import Path
from natsort import natsorted

PAIRS_MISREG_JOB_MARKER = "_pairs_misreg_"
# alosStack steps that write psfilt progress or blank lines to *.e
ALOS2_STEPS_WITH_PROGRESS_LINES = ('diff_look_filt', 'ion_correct_filt', 'ion_subband', 'resample_common_grid', 'mosaic_interferogram')
# argparse usage errors: the command never ran (e.g. geocode.py -bbox with a negative latitude, FA 11/2026)
ARGPARSE_ERROR_STRINGS = [
    'error: argument',
    'error: unrecognized arguments',
    'error: the following arguments are required',
]
ESD_PAIRS_MISREG_PHRASE = "No points left for reliable ESD estimate"
USER_ERROR_ESD_PAIRS_MISREG = (
    "No points left for reliable ESD estimate (NESD coregistration)."
)

AZIMUTH_LIST_SIZE = re.compile(
    r'File "[^"\n]*estimateAzimuthMisreg\.py", line \d+, in main\s+'
    r"if val\.size\s*==\s*0\s*:\s+"
    r"(?:[~^]+\s+)?"
    r"AttributeError: 'list' object has no attribute 'size'"
)
USER_ERROR_AZIMUTH_OVERLAP = (
    "estimateAzimuthMisreg.py failed at val.size. Check the paired .o file for "
    "skipped burst overlaps and verify that the MinSAR ISCE2 patch is installed. "
    "If there is no overlap, consider --geometry or wider burst coverage."
)


def job_output_canonical_path(path):
    """Stable path identity for pairing diagnosed *.e paths with generic-loop file names."""
    return os.path.normpath(os.path.abspath(path))


def sentinel_download_dir(project_dir):
    """BURST for burst downloads, SLC for full-SLC downloads."""
    slc_dir = os.path.join(project_dir, 'SLC')
    burst_dir = os.path.join(project_dir, 'BURST')
    if os.path.isdir(burst_dir) and not os.path.isdir(slc_dir):
        return burst_dir
    return slc_dir


EXCLUDED_FROM_STACK = 'dates_excluded_from_stack.txt'
EXCLUDED_AT_RUN_04 = 'dates_excluded_at_run_04.txt'


def load_excluded_dates(project_dir):
    """Map YYYYMMDD -> 'REASON DETAIL' from dates_excluded_from_stack.txt in the download dir."""
    excluded_file = os.path.join(sentinel_download_dir(project_dir), EXCLUDED_FROM_STACK)
    entries = {}
    if not os.path.isfile(excluded_file):
        return entries
    with open(excluded_file) as f:
        for line in f:
            if len(line) >= 8 and line[:8].isdigit():
                entries[line[:8]] = ' '.join(line[8:].split())
    return entries


def date_from_job_output_basename(path):
    """Extract YYYYMMDD from run_*_0_YYYYMMDD_JID.e style paths."""
    parts = os.path.basename(path).split('_')
    for part in parts:
        if len(part) == 8 and part.isdigit():
            return part
    return None


def record_pairs_misreg_esd_errors(job_name, error_files, matched_error_strings, esd_diagnosed_e_files):
    """
    Report each distinct Sentinel-1 pairs_misreg diagnostic once per job scan;
    add matching *.e paths to esd_diagnosed_e_files so generic 'Traceback' is not duplicated.
    """
    if PAIRS_MISREG_JOB_MARKER not in job_name:
        return
    printed = set()
    for ef in error_files:
        text = Path(ef).read_text(errors="replace")
        messages = []
        if ESD_PAIRS_MISREG_PHRASE in text:
            messages.append(USER_ERROR_ESD_PAIRS_MISREG)
        if AZIMUTH_LIST_SIZE.search(text):
            messages.append(USER_ERROR_AZIMUTH_OVERLAP)
        # Keep the generic error when another traceback shares this log.
        if messages and text.count("Traceback (most recent call last)") <= 1:
            esd_diagnosed_e_files.add(job_output_canonical_path(ef))
        for message in messages:
            if message not in printed:
                print(message)
                printed.add(message)
            matched_error_strings.append(message + " (" + os.path.basename(ef) + ")\n")


def cmd_line_parser(iargs=None):

    parser = argparse.ArgumentParser(description='Check job outputs')
    parser.add_argument('job_files', nargs='+', type=str, help='batch job name:\n')

    inps = parser.parse_args(args=iargs)

    return inps


def main(iargs=None):

    inps = cmd_line_parser(iargs)
    work_dir = os.path.dirname(os.path.abspath(inps.job_files[0]))

    project_dir = os.path.dirname(work_dir)
    run_files_dir=project_dir + '/run_files'

    if 'miaplpy' in project_dir:
        project_dir = os.path.dirname(os.path.dirname(os.path.abspath(project_dir)))

    known_issues_file = os.path.join(os.getenv('MINSAR_HOME'), 'docs/known_issues.md')

    error_happened = False
    data_problems_strings_out_files = [
                    'There appears to be a gap between slices. Cannot stitch them successfully',
                    'SLCs are sliced differently with different versions of the processor',
                    'No annotation xml file found in zip file',
                    'mismatched tag: line 77, column 6',
                    'no element found: line',
                    'not well-formed (invalid token)'
                    ]
    data_problems_strings_error_files = [
                    'does not exist in the file system, and is not recognized as a supported dataset name'
                    ]
    data_problems_strings_run_04 = [
                    'FileNotFoundError: [Errno 2] No such file or directory:'
                    ]
    different_number_of_bursts_string = [
                    'has different number of bursts',
                    ]
    error_strings = [
                    'Segmentation fault',
                    'Bus',
                    'Aborted',
                    #'ERROR',          FA 11/21:  commented because
                    ' Error',
                    'FileNotFoundError',
                    'IOErr',
                    'Traceback',
                    'stripmapWrapper.py: command not found'
                    ] + ARGPARSE_ERROR_STRINGS
                    #'Exiting ...',                # remove if above works fine (5/21)
                    #'FileNotFoundError: [Errno 2] No such file or directory: '/tmp/secondarys/20190917/IW2.xml'
# Explanation 11/2021 for 'ERROR' removal from error_strings
# The data problem error message below appeared in a run_02*.e file.  I therefore separated into  data_problems_strings_out_files and data_problems_strings_error_files.
# I had to remove 'ERROR' as `ERROR 4` remains in an run_*.e file it still raises an exception. 
# If `ERROR` needs to be in `error_strings` an alternative could be to remove the problem run_02*.e file 
# ERROR 4: `/vsizip/S1A_IW_SLC__1SDV_20161115T141647_20161115T141714_013954_016796_D68D.zip/S1A_IW_SLC__1SDV_20161115T141647_20161115T141714_013954_016796_D68D.SAFE/measurement/s1a-iw2-slc-vv-20161115t141647-20161115t141712-013954-016796-005.tiff' does not exist in the file system, and is not recognized as a supported dataset name.
# FA 12/22: same error message ca be productde by miaplpy_load_data (changed to "if 'unpack_secondary_slc' in job_name or or 'miaplpy_generate_ifgram' in job_name:")
    miaplpy_error_strings = [
                    'ERROR 4: ',
                    'NaN or infinity found in input float data',
                    'Out of memory',
                    'Traceback'
                    ]

    job_names=[]
    for job_file in inps.job_files:
        tmp=job_file.split('.')
        job_names.append('.'.join(tmp[0:-1]))

    job_file = inps.job_files[0]
    job_name = job_names[0]

    if 'run_' in job_name:
        run_file_base = '_'.join(job_name.split('_')[:-1])
    else:
        run_file_base = job_name

    matched_error_strings = []
    matched_data_problem_strings = []
    for job_name in job_names:
       esd_diagnosed_e_files = set()

       print('checking *.e, *.o from ' + job_name + '.job')

       # preprocess *.e files
       if 'filter_coherence' in job_name or 'run_09_igram' in job_name or 'miaplpy_generate_ifgram' in job_name:               # run_09_igram is for stripmap
           putils.remove_line_counter_lines_from_error_files(run_file=job_name)
       if any(step in job_name for step in ALOS2_STEPS_WITH_PROGRESS_LINES):
           putils.remove_filter_progress_lines_from_error_files(run_file=job_name)
       if 'smallbaseline_wrapper' in job_name or 'miaplpy_invert_network' in job_name or 'mintpy_timeseries_correction' in job_name:   # dask errors
           putils.remove_dask_error_lines_from_error_files(run_file=job_name)
           putils.remove_dask_error_lines_from_stdout_files(run_file=job_name)
           putils.remove_download_retry_lines_from_error_files(run_file=job_name)

       # 5/21: sometimes not working. Move before loop using run_file_base ??
       putils.remove_zero_size_or_length_error_files(run_file=job_name)
       putils.remove_launcher_message_from_error_file(run_file=job_name)
       putils.remove_ssh_warning_message_from_error_file(run_file=job_name)
       putils.remove_processing_line_from_error_files(run_file=job_name)
       putils.remove_zero_size_or_length_error_files(run_file=job_name)
       putils.remove_timeout_error_files(run_file=job_name)

       # analyze *.e and *.o files
       error_files = natsorted( glob.glob(job_name + '*.e') )
       out_files = natsorted( glob.glob(job_name + '*.o') )

       # FA 12/22:  add miaplpy_load_data here (and remove below) once miaplpyApp.py supports run_files_tmp`
       #if 'unpack_secondary_slc' in job_name or 'miaplpy_load_data' in job_name:               
       if 'unpack_secondary_slc' in job_name:               
          for file in list(out_files):
              for string in data_problems_strings_out_files:
                  if check_words_in_file(file, string):
                      date = file.split("_")[-2]
                      print( 'WARNING: \"' + string + '\" found in ' + os.path.basename(file) + ': removing ' + date + ' from run_files ')
                      putils.run_remove_date_from_run_files(run_files_dir=run_files_dir, date=date, start_run_file = 3 )
                      with open(run_files_dir + '/removed_dates.txt', 'a') as rd:
                          rd.writelines('run_02: removing ' + date + ', \"' + string + '\" found in ' + os.path.basename(file) + ' \n')
                      num_lines = sum(1 for line in open(run_files_dir + '/removed_dates.txt'))
          for file in list(error_files):
              for string in data_problems_strings_error_files:
                  if check_words_in_file(file, string):
                      date = file.split("_")[-2]
                      print( 'WARNING: \"' + string + '\" found in ' + os.path.basename(file) + ': removing ' + date + ' from run_files ')
                      putils.run_remove_date_from_run_files(run_files_dir=run_files_dir, date=date, start_run_file = 3 )
                      with open(run_files_dir + '/removed_dates.txt', 'a') as rd:
                          rd.writelines('run_02: removing ' + date + ', \"' + string + '\" found in ' + os.path.basename(file) + ' \n')

          try: 
              num_lines = sum(1 for line in open(run_files_dir + '/removed_dates.txt'))
              if (num_lines >= 10):
                 shutil.copy(run_files_dir + '/removed_dates.txt', project_dir + '/out_' + os.path.basename(job_name) + '.e')
                 raise RuntimeError('Too many bad data: ', num_lines)
          except:
               pass

       # this covers missing frames: run_files are generated although a frame in the middle is missing
       if 'fullBurst_geo2rdr' in job_name:
          excluded_dates = load_excluded_dates(project_dir)
          run_04_log = os.path.join(sentinel_download_dir(project_dir), EXCLUDED_AT_RUN_04)
          for file in list(error_files):
              date = date_from_job_output_basename(file)
              if date in excluded_dates:
                  print('WARNING: {} is listed in {} ({}): removing from run_files'.format(date, EXCLUDED_FROM_STACK, excluded_dates[date]))
                  putils.log_excluded_date(run_04_log, date, 'excluded_before', excluded_dates[date])
                  putils.run_remove_date_from_run_files(run_files_dir=run_files_dir, date=date, start_run_file=4)
                  for secondary_date_dir in (
                      os.path.join(project_dir, 'secondarys', date),
                      os.path.join(project_dir, 'coreg_secondarys', date),
                  ):
                      try:
                          shutil.rmtree(secondary_date_dir)
                      except OSError:
                          pass
                  with open(run_files_dir + '/removed_dates.txt', 'a') as rd:
                      rd.writelines('run_04: removing {} ({})\n'.format(date, EXCLUDED_FROM_STACK))
                  out_dir = run_files_dir + '/stdout_run_04_fullBurst_geo2rdr'
                  os.makedirs(out_dir, exist_ok=True)
                  if os.path.isfile(file):
                      shutil.move(file, out_dir + '/' + os.path.basename(file))
                  error_files.remove(file)
                  continue

              for string in data_problems_strings_run_04:
                  if check_words_in_file(file, string):
                      date = file.split("_")[-2]
                      missing_iw = putils.infer_missing_iw_from_error_file(file)
                      putils.log_excluded_date(run_04_log, date, 'missing_subswath', 'missing=' + (missing_iw or 'unknown'))
                      print( 'WARNING: \"' + string + '\" found in ' + os.path.basename(file) + ': removing ' + date + ' from run_files ')
                      putils.run_remove_date_from_run_files(run_files_dir=run_files_dir, date=date, start_run_file = 4 )
                      secondary_date_dir = project_dir + '/coreg_secondarys/' + date
                      try:
                         shutil.rmtree(secondary_date_dir)
                      except:
                         pass
                      with open(run_files_dir + '/removed_dates.txt', 'a') as rd:
                          rd.writelines('run_04: removing ' + date + ', \"' + string + '\" found in ' + os.path.basename(file) + ' \n')
                          rd.writelines('run_04: removing directory ' + secondary_date_dir + ' \n')

                      out_dir = run_files_dir + '/stdout_run_04_fullBurst_geo2rdr'
                      os.makedirs(out_dir, exist_ok=True)
                      shutil.move(file, out_dir + '/' + os.path.basename(file))
                      error_files.remove(file)
                      break

       if 'extract_stack_valid_region' in job_name:               
          for file in list(out_files):
              string = different_number_of_bursts_string[0]
              if check_words_in_file(file, string):
                 #matched_data_problem_strings.append('Warning: \"' + string + '\" found in ' + file + '\n')
                 print( 'Warning: \"' + string + '\" found in ' + file )
                 with open(file) as fo:
                      problem_dates=[]
                      lines = fo.readlines()
                      for line in lines:
                          if 'WARNING:' in line:
                              date = line.split(' ')[1]
                              problem_dates.append(date)
                 
                 problem_dates = list(set(problem_dates))
                 problem_dates = natsorted(problem_dates)
                 for date in problem_dates:
                      print( 'WARNING: \"' + string + '\" found in ' + os.path.basename(file) + ': removing ' + date + ' from run_files ')
                      putils.run_remove_date_from_run_files(run_files_dir=run_files_dir, date=date, start_run_file = 7 )
                      with open(run_files_dir + '/removed_dates.txt', 'a') as rd:
                          rd.writelines('run_06: removing ' + date + ', \"' + string + '\" found in ' + os.path.basename(file) + ' \n')

                 # exit if too many removed dates
                 num_lines = sum(1 for line in open(run_files_dir + '/removed_dates.txt'))
                 if (num_lines >= 30):
                    #shutil.copy(run_files_dir + '/removed_dates.txt', project_dir + '/out_run_06_removed_dates.txt')
                    shutil.copy(run_files_dir + '/removed_dates.txt', project_dir + '/out_' + os.path.basename(job_name) + '.e')
                    raise RuntimeError('Too many dates with missing bursts (limit is 30): ', num_lines)

       record_pairs_misreg_esd_errors(
           job_name, error_files, matched_error_strings, esd_diagnosed_e_files
       )

       job_error_strings = list(error_strings)
       if 'unpack_topo_reference' in job_name or 'unpack_secondary_slc' in job_name:
           # ISCE skips the swath and continues
           job_error_strings.append('Input/output error')

       for file in error_files + out_files:
           for error_string in job_error_strings:
               if (
                   error_string == "Traceback"
                   and job_output_canonical_path(file) in esd_diagnosed_e_files
               ):
                   continue
               if error_string_in_task_output(file, error_string):
                   if skip_error(file, error_string):
                       break
                   matched_error_strings.append('Error: \"' + error_string + '\" found in ' + file + '\n')
                   print( 'Error: \"' + error_string + '\" found in ' + file )

       # FA 12/22: this covers the following data problem error (move to run_02 above once miaplpyApp supports run_files_tmp)
       # ERROR 4: `/vsizip//scratch/05861/tg851601/MiamiSenAT48/SLC/S1A_IW_SLC__1SDV_20150921T232737_20150921T232806_007820_00AE3B_0A60.zip/S1A_IW_SLC__1SDV_20150921T232737_20150921T232806_007820_00AE3B_0A60.SAFE/
       # measurement/s1a-iw3-slc-vv-20150921t232739-20150921t232806-007820-00ae3b-006.tiff' does not exist in the file system, and is not recognized as a supported dataset name.
       if 'miaplpy' in job_name:
           for file in error_files + out_files:
               for error_string in miaplpy_error_strings:          # FA 12/22  We need to do this check only for run_05_miaplpy_unwrap_ifgram
                   if check_words_in_file(file, error_string):
                       if skip_error(file, error_string):
                           break
                       matched_error_strings.append('Error: \"' + error_string + '\" found in ' + file + '\n')
                       print( 'Error: \"' + error_string + '\" found in ' + file )

    if len(matched_data_problem_strings) != 0:
        with open(run_file_base + '_data_problem_matches.e', 'w') as f:
            f.write(''.join(matched_data_problem_strings))
    elif len(matched_error_strings) != 0:
        with open(run_file_base + '_error_matches.e', 'w') as f:
            f.write(''.join(matched_error_strings))
    else:
        print("no error found")
        
    if 'run_' in job_name or 'smallbaseline_wrapper' in job_name:
       putils.concatenate_error_files(run_file=run_file_base, work_dir=project_dir)
    else:
       out_error_file = project_dir + '/out_' + os.path.basename(job_name) + '.e'
       if len(error_files) == 0:
           Path(out_error_file).touch()
       else:
           shutil.copy(error_files[-1], out_error_file)

    # exit for errors
    if len(matched_error_strings) + len(matched_data_problem_strings) != 0:
        print('For known issues see https://github.com/geodesymiami/minsar/tree/master/docs/known_issues.md')
        raise RuntimeError('Error in run_file: ' + run_file_base)

    # move only if there was no error (horzvert keeps *.o/*.e next to the .job)
    if len(os.path.dirname(run_file_base))==0:
       run_file = os.getcwd() + '/' + run_file_base
    if 'horzvert_timeseries' not in job_name:
        putils.move_out_job_files_to_stdout(run_file=run_file_base)

    return


###########################################################################################
def skip_error(file, error_string):
    """ skip error for merge_reference step if contains has different number of bursts (7) than the reference (9)  """
    """ https://github.com/geodesymiami/minsar/issues/436  """
    """ prior to https://github.com/isce-framework/isce2/pull/195 it did not raise exception  """

    skip = False

    if 'merge_reference_secondary_slc' in file or 'merge_burst_igram' in file:
       with open(file) as f:
        lines=f.read()
        if 'has different number of bursts' in lines and 'than the reference' in lines:
           skip = True

    if 'smallbaseline_wrapper' in file:
        if error_match_is_http_error_warning(file):
           skip = True

    with open(file) as f:
       lines=f.read()
       if '--- Logging error ---' in lines or '---Loggingerror---' in lines:
            skip = True

    return skip

###########################################################################################
def error_string_in_task_output(file, error_string):
    """True if error_string is in file, ignoring the launcher's echo of retry_on_output_string.bash commands that contain it."""
    with open(file, errors='replace') as f:
        return any(error_string in line and 'retry_on_output_string.bash' not in line for line in f)

###########################################################################################
def error_match_is_http_error_warning(errfile):

    string = "WARNING - Recovering from HTTP error [500 Internal Server Error]"

    if check_words_in_file(errfile, string):
        return True
    else:
        return False

###########################################################################################
if __name__ == "__main__":
    main()


