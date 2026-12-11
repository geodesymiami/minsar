#!/usr/bin/env python3
#####################################
#Author: Sara Mirzaee
# based on stackSentinel.py
#####################################
import os
import shlex
import sys
import subprocess
from argparse import Namespace
import shutil
import glob
import math
import re
from minsar.utils.alos2_run_files import parse_alos2_pairs, write_alos2_run_files
from minsar.utils.process_utilities import get_minsar_aoi, is_alos2_template, make_run_list, stack_option
from minsar.utils.template_exclude_dates import normalize_exclude_dates_arg
from minsar.objects.auto_defaults import PathFind
import contextlib
from minsar.objects import message_rsmas
import logging
import xml.etree.ElementTree as ET
mpl_logger = logging.getLogger('matplotlib')
mpl_logger.setLevel(logging.WARNING)

pathObj = PathFind()
###########################################

# options that do not change the products of an existing stack
STACK_SIGNATURE_EXCLUDED_OPTIONS = ['reference_date', 'start_date', 'stop_date', 'exclude_dates', 'include_dates', 'text_cmd', 'useGPU', 'num_process', 'num_process4topo']


def stack_command_options(stack_template, excluded=()):
    """Return the stackSentinel.py / stackStripMap.py command line options for the ISCE-named template dict."""
    command_options = []
    for item in stack_template:
        if item in excluded:
            continue
        if item in ['useGPU', 'rmFilter', 'nofocus', 'zero', 'applyWaterMask']:
            if stack_template[item] in ['True', True]:
                command_options.append('--' + item)
        elif item in ['bbox', 'swath_num']:
            command_options.append('--' + item)
            command_options.append('"{}"'.format(stack_template[item]))
        elif stack_template[item]:
            command_options.append('--' + item)
            command_options.append(stack_template[item])
    return command_options


def stack_options_signature(stack_template):
    """Return the stack options that must stay the same when a stack is updated, as one string."""
    return ' '.join(str(x) for x in stack_command_options(stack_template, excluded=STACK_SIGNATURE_EXCLUDED_OPTIONS))



def _alos2_swath_property(template, key):
    """Return an alos2Stack swath number, or None when the key is unset."""
    value = str(template.get(key, 'auto')).strip()
    if value.lower() in ('', 'auto', 'none'):
        return None
    try:
        return str(int(value))
    except ValueError as exc:
        raise RuntimeError(f'{key} must be an integer, got {value!r}') from exc


def _alos2_crop_command(template, template_file, work_dir):
    """crop_alos2_dates.py for alos2Stack.cropAzimuth = yes (--crop-azimuth), else None."""
    value = str(template.get('alos2Stack.cropAzimuth', 'auto')).strip().lower()
    if value in ('', 'auto', 'none', 'no', 'false'):
        return None
    if value not in ('yes', 'true'):
        raise RuntimeError(f'alos2Stack.cropAzimuth must be yes or no, got {value!r}')
    return f'crop_alos2_dates.py {shlex.quote(os.path.abspath(template_file))} --work-dir {shlex.quote(os.path.abspath(work_dir))}'


def _alos2_excluded_dates(template):
    """Return minsar.excludeDates as alosStack YYMMDD dates."""
    value = str(template.get('minsar.excludeDates', 'auto'))
    return [date[2:] for date in normalize_exclude_dates_arg(value).split(',') if date]


SCANSAR_LOOKS1 = (1, 14)   # ISCE looks 1 (range, azimuth) for ALOS-2 ScanSAR


def _alos2_look_properties(template):
    """Return alosStack.xml look properties for alos2Stack.rangeLooks and azimuthLooks (ScanSAR).

    The template values are the final looks. Looks 1 stay at the ISCE ScanSAR values (1 x 14) and
    looks 2 = final looks / looks 1. Both auto returns {} and ISCE uses its default for the mode.
    """
    looks = {}
    for key in ('alos2Stack.rangeLooks', 'alos2Stack.azimuthLooks'):
        value = str(template.get(key, 'auto')).strip()
        if value.lower() in ('', 'auto', 'none'):
            continue
        try:
            looks[key] = int(value)
        except ValueError as exc:
            raise RuntimeError(f'{key} must be an integer, got {value!r}') from exc
        if looks[key] < 1:
            raise RuntimeError(f'{key} must be 1 or larger, got {value!r}')
    if not looks:
        return {}
    if len(looks) != 2:
        raise RuntimeError('Set both alos2Stack.rangeLooks and alos2Stack.azimuthLooks, or neither')
    range_looks1, azimuth_looks1 = SCANSAR_LOOKS1
    range_looks, azimuth_looks = looks['alos2Stack.rangeLooks'], looks['alos2Stack.azimuthLooks']
    if range_looks % range_looks1 or azimuth_looks % azimuth_looks1:
        raise RuntimeError(f'alos2Stack.azimuthLooks must be a multiple of {azimuth_looks1} (ScanSAR), got {azimuth_looks}')
    return {
        'number of range looks 1': range_looks1,
        'number of azimuth looks 1': azimuth_looks1,
        'number of range looks 2': range_looks // range_looks1,
        'number of azimuth looks 2': azimuth_looks // azimuth_looks1,
    }


def _template_value(template, key):
    """Return the stripped template value, or None for unset, auto and none."""
    value = str(template.get(key, 'auto')).strip()
    return None if value.lower() in ('', 'auto', 'none', 'no') else value


def _alos2_float_property(template, key, low=None, high=None):
    value = _template_value(template, key)
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError as exc:
        raise RuntimeError(f'{key} must be a number, got {value!r}') from exc
    if (low is not None and number < low) or (high is not None and number > high):
        raise RuntimeError(f'{key} must be between {low} and {high}, got {value!r}')
    return number


def _alos2_frames(template):
    """Return alos2Stack.frames, else asf.frame (the downloaded frames), as 4-digit strings; None for all frames."""
    key = 'alos2Stack.frames' if _template_value(template, 'alos2Stack.frames') else 'asf.frame'
    value = _template_value(template, key)
    if value is None:
        return None
    frames = [frame for frame in re.split(r'[,\s]+', value) if frame]
    bad = [frame for frame in frames if not re.fullmatch(r'\d{4}', frame)]
    if bad:
        raise RuntimeError(f"{key} must be 4-digit frame numbers, got {' '.join(bad)}")
    return frames


def _alos2_dates_missing_frames(slc_dir, date_dirs, frames):
    """Return the YYMMDD date dirs that lack a leader file for any of the given frames (read_data.py would fail on them)."""
    return [date for date in date_dirs
            if any(not glob.glob(os.path.join(slc_dir, date, f'LED-ALOS2*{frame}-*')) for frame in frames)]


def _alos2_network_properties(template):
    """Return alosStack.xml properties for the alos2Stack filter, pair and frame keys. Unset keys keep the alosStack defaults."""
    properties = {
        'interferogram filter strength': _alos2_float_property(template, 'alos2Stack.filtStrength', 0.0, 1.0),
        'pair time span minimum in years': _alos2_float_property(template, 'alos2Stack.pairTimeSpanMin', 0.0),
        'pair time span maximum in years': _alos2_float_property(template, 'alos2Stack.pairTimeSpanMax', 0.0),
        'pairs to be included': parse_alos2_pairs(template.get('alos2Stack.includePairs', 'auto'), 'alos2Stack.includePairs') or None,
        'pairs to be excluded': parse_alos2_pairs(template.get('alos2Stack.excludePairs', 'auto'), 'alos2Stack.excludePairs') or None,
        'frames': _alos2_frames(template),
    }
    return {name: value for name, value in properties.items() if value is not None}


class CreateRun:

    def __init__(self, inps):

        self.work_dir = inps.work_dir
        self.prefix = inps.prefix
        self.is_alos2_stack = inps.prefix == 'stripmap' and is_alos2_template(inps.template)
        if inps.prefix == 'tops':
            self.workflow = inps.template['topsStack.workflow']
        self.geo_reference_dir = os.path.join(self.work_dir, pathObj.georeferencedir)
        self.miaplpy_dir = os.path.join(self.work_dir, pathObj.miaplpydir)

        self.inps = inps
        self.inps.custom_template_file = inps.custom_template_file

        self.command_options = stack_command_options(inps.Stack_template)

        # stackSentinel.py updates a stack with coregistered dates; the misregistration inversion needs the old pairs
        stack_update = inps.prefix == 'tops' and bool(glob.glob(os.path.join(inps.work_dir, 'coreg_secondarys', '[0-9]*')))
        clean_list = pathObj.isce_clean_list()
        for item in clean_list[0]:
            if stack_update and item in ['misreg', 'stack']:
                continue
            if os.path.isdir(os.path.join(inps.work_dir, item)):
                shutil.rmtree(os.path.join(inps.work_dir, item))

        return

    def run_stack_workflow(self):        # This part is for isce stack run_files
        if self.is_alos2_stack:
            self._run_alos2_stack()
            return
        elif self.prefix == 'tops':
            message_rsmas.log(self.work_dir, 'stackSentinel.py' + ' ' + ' '.join(self.command_options))
            cmd = 'export PATH=$ISCE_STACK/topsStack:$PATH; stackSentinel.py' + ' ' + ' '.join(self.command_options)

        else:
            message_rsmas.log(self.work_dir, 'stackStripMap.py' + ' ' + ' '.join(self.command_options))
            cmd = 'export PATH=$ISCE_STACK/stripmapStack:$PATH; stackStripMap.py' + ' ' + ' '.join(self.command_options)
        
        system_path = os.getenv('PATH')

        print (cmd)
        status = subprocess.Popen(cmd, shell=True).wait()
        if status != 0:
             raise Exception('ERROR in create_runfiles.py')

        os.environ['PATH'] = system_path

        woke_PBS_job_files=glob.glob(self.work_dir + '/run_files/*.job')
        for f in woke_PBS_job_files:
            os.remove(f)
        
        return

    def _run_alos2_stack(self):
        """Create alosStack XML and script-style MinSAR run files."""
        slc_dir = os.path.abspath(stack_option(self.inps.template, 'slcDir') or os.path.join(self.work_dir, 'SLC'))
        date_dirs = sorted(
            os.path.basename(path)
            for path in glob.glob(os.path.join(slc_dir, '[0-9]' * 6))
            if os.path.isdir(path)
        )
        if not date_dirs:
            raise RuntimeError(f'No alosStack YYMMDD acquisition directories found in {slc_dir}')

        dem_file = os.path.abspath(stack_option(self.inps.template, 'demDir'))
        if os.path.isdir(dem_file):
            dem_matches = sorted(glob.glob(os.path.join(dem_file, '*.wgs84')))
            if not dem_matches:
                dem_matches = sorted(glob.glob(os.path.join(dem_file, '*.dem')))
            if not dem_matches:
                raise RuntimeError(f'No DEM file found in {dem_file}')
            dem_file = dem_matches[0]
        # geocode all that is processed: the selected swaths, not only minsar.aoi
        aoi = ','.join(str(number) for number in get_minsar_aoi(self.inps.template))
        swaths_command = ['get_alos2_swaths.py', aoi, slc_dir, self.inps.custom_template_file, '--footprint']
        geocode_box = subprocess.run(swaths_command, check=True, capture_output=True, text=True).stdout.strip().splitlines()[-1]
        water_body = self.inps.template.get('alos2Stack.waterBody', 'auto')
        if water_body in (None, 'None', 'auto'):
            matches = sorted(glob.glob(os.path.join(os.path.dirname(dem_file), '*.wbd')))
            if not matches:
                south, north, west, east = map(float, geocode_box.split())
                command = [
                    'wbd.py',
                    str(math.floor(south)),
                    str(math.ceil(north)),
                    str(math.floor(west)),
                    str(math.ceil(east)),
                    '-u',
                    'https://e4ftl01.cr.usgs.gov/DP133/SRTM/SRTMSWBD.003/2000.02.11',
                ]
                subprocess.run(command, cwd=os.path.dirname(dem_file), check=True)
                matches = sorted(glob.glob(os.path.join(os.path.dirname(dem_file), '*.wbd')))
            if not matches:
                raise RuntimeError('No water-body file found. Set alos2Stack.waterBody explicitly.')
            water_body = matches[0]
        water_body = os.path.abspath(water_body)
        subprocess.run(['fixImageXml.py', '-i', water_body, '-f'], check=True)

        excluded_dates = _alos2_excluded_dates(self.inps.template)
        frames = _alos2_frames(self.inps.template)
        dates_missing_frames = _alos2_dates_missing_frames(slc_dir, date_dirs, frames) if frames else []
        if dates_missing_frames:
            print(f"Dates without frames {' '.join(frames)}: {' '.join(dates_missing_frames)}")
            excluded_dates = sorted(set(excluded_dates) | set(dates_missing_frames))
        reference_date = stack_option(self.inps.template, 'referenceDate')
        if reference_date not in (None, 'None', 'auto') and reference_date[-6:] in dates_missing_frames:
            raise RuntimeError(f"ALOS-2 reference date {reference_date} lacks frames {' '.join(frames)}")
        if reference_date in (None, 'None', 'auto'):
            reference_date = next((date for date in date_dirs if date not in excluded_dates), None)
            if reference_date is None:
                raise RuntimeError(f'minsar.excludeDates excludes every date in {slc_dir}')
        if len(reference_date) == 8:
            reference_date = reference_date[2:]
        if reference_date not in date_dirs:
            raise RuntimeError(f'ALOS-2 reference date {reference_date} is not present in {slc_dir}')
        if reference_date in excluded_dates:
            raise RuntimeError(f'ALOS-2 reference date {reference_date} is in minsar.excludeDates')

        do_ionosphere = str(self.inps.template.get('alos2Stack.doIonosphere', 'False')).strip().lower() == 'true'
        apply_ionosphere = str(self.inps.template.get('alos2Stack.applyIonosphere', 'False')).strip().lower() == 'true'
        if do_ionosphere != apply_ionosphere:
            raise RuntimeError('alos2Stack.doIonosphere and alos2Stack.applyIonosphere must both be True or both be False')

        root = ET.Element('stack')
        component = ET.SubElement(root, 'component', {'name': 'stackinsar'})
        properties = {
            'data directory': slc_dir,
            'dem for coregistration': dem_file,
            'dem for geocoding': dem_file,
            'water body': water_body,
            'reference date of the stack': reference_date,
            'polarization': self.inps.template.get('alos2Stack.polarization', 'HH'),
            'number of subsequent dates': self.inps.template.get('alos2Stack.numberOfSubsequentDates', '4'),
            'geocode bounding box': f"[{geocode_box.replace(' ', ', ')}]",
            'do ionospheric phase estimation': do_ionosphere,
            'apply ionospheric phase correction': apply_ionosphere,
            # dates_resampled and pairs exist after earlier steps, including a failed step 5.
            'reprocess already processed dates': 'True',
            'reprocess already processed pairs': 'True',
            'reprocess already processed pairs for estimating ionosphere': 'True',
        }
        starting_swath = _alos2_swath_property(self.inps.template, 'alos2Stack.startingSwath')
        ending_swath = _alos2_swath_property(self.inps.template, 'alos2Stack.endingSwath')
        if (starting_swath is None) != (ending_swath is None):
            raise RuntimeError('Set both alos2Stack.startingSwath and alos2Stack.endingSwath, or neither')
        if starting_swath is not None:
            properties['starting swath'] = starting_swath
            properties['ending swath'] = ending_swath
        properties.update(_alos2_look_properties(self.inps.template))
        properties.update(_alos2_network_properties(self.inps.template))
        if excluded_dates:
            # create_cmds.py takes the dates to process from the pairs, so this drops the dates from every step
            properties['dates to be excluded'] = str(excluded_dates)
        for name, value in properties.items():
            node = ET.SubElement(component, 'property', {'name': name})
            node.text = str(value)

        xml_path = os.path.join(self.work_dir, 'alosStack.xml')
        ET.indent(root)
        ET.ElementTree(root).write(xml_path, encoding='utf-8', xml_declaration=True)

        command = [os.path.join(os.getenv('ISCE_STACK'), 'alosStack', 'create_cmds.py'), '-stack_par', xml_path]
        message_rsmas.log(self.work_dir, ' '.join(command))
        print(' '.join(command))
        subprocess.run(command, cwd=self.work_dir, check=True)

        sources = [os.path.join(self.work_dir, f'cmd_{index}.sh') for index in range(1, 5)]
        if not any(os.path.isfile(source) for source in sources):
            print('no alosStack command scripts were generated; no run files written.')
            return
        missing = [os.path.basename(source) for source in sources if not os.path.isfile(source)]
        if missing:
            raise RuntimeError('alosStack wrote only some command scripts; missing ' + ', '.join(missing))

        command_dir = os.path.join(self.work_dir, 'alos2_cmds')
        os.makedirs(command_dir, exist_ok=True)
        for source in sources:
            destination = os.path.join(command_dir, os.path.basename(source))
            shutil.move(source, destination)
        run_dir = os.path.join(self.work_dir, 'run_files')
        write_alos2_run_files(command_dir, run_dir, self.work_dir,
                              unwrap_method=self.inps.template.get('alos2Stack.unwMethod', 'auto'),
                              ion_exclude_pairs=self.inps.template.get('alos2Stack.ionExcludePairs', 'auto'),
                              whirlwind_conncomp_min_coherence=self.inps.template.get('alos2Stack.whirlwind.connCompMinCoherence', 'auto'),
                              after_read_command=_alos2_crop_command(self.inps.template, self.inps.custom_template_file, self.work_dir))

