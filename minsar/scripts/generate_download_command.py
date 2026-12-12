#!/usr/bin/env python3

import os
import sys
import re
import shlex
import argparse
from minsar.objects.dataset_template import Template
from minsar.objects import message_rsmas
from minsar.objects.auto_defaults import PathFind
from minsar.utils import process_utilities as putils
from minsar.utils.sar_platform import search_key, search_option

pathObj = PathFind()
inps = None


def _quote_ssaraopt_arg(arg: str) -> str:
    """Format --key=value for shell/cmd files; quote values with spaces or parentheses."""
    if not arg.startswith('--') or '=' not in arg:
        return arg
    key, value = arg.split('=', 1)
    value = value.strip().strip("'\"")
    if re.search(r'[\s()]', value):
        value = value.replace('"', '\\"')
        return f'{key}="{value}"'
    return f'{key}={value}'


def _join_cmd(args: list[str]) -> str:
    return ' '.join(_quote_ssaraopt_arg(a) for a in args)


def _expand_sentinel1_platform(value: str) -> str:
    """Add SENTINEL-1C and SENTINEL-1D to a Sentinel-1 platform list."""
    parts = [p.strip().strip("'\"") for p in value.split(',') if p.strip()]
    if not any(p.upper().startswith('SENTINEL-1') for p in parts):
        return value
    have = {p.upper() for p in parts}
    out = list(parts)
    for extra in ('SENTINEL-1C', 'SENTINEL-1D'):
        if extra not in have:
            out.append(extra)
    return ','.join(out)


def _expand_platform_args(args: list[str]) -> list[str]:
    expanded = []
    for arg in args:
        if arg.startswith('--platform='):
            expanded.append('--platform=' + _expand_sentinel1_platform(arg.split('=', 1)[1]))
        else:
            expanded.append(arg)
    return expanded


##############################################################################
EXAMPLE = """example:
    generate_download_command.py $TE/GalapagosSenDT128.template

       --delta-lat DELTA_LAT
                        delta to add to the latitude of minsar.aoi, default is 0.1
       --exclude-season EXCLUDESEASON
                        recurring excluded window for ASF downloads, format MMDD-MMDD, e.g. 1005-0320
       --parallel PARALLEL   determines whether a parallel download is required with a yes/no
       --processes PROCESSES
                        specifies number of processes for the parallel download, if no value is provided then the number of processors from os.cpu_count() is used
"""

DESCRIPTION = ("""
     Creates download command download_ssara.cmd containing intersectsWith='Polygon((...))'.
     If the string is not given in *template file, it is created from minsar.aoi.
""")

def create_parser():
    synopsis = 'Create download commands'
    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('custom_template_file', help='custom template with option settings.\n')
    parser.add_argument('--triplets', dest='triplets_flag', action='store_true', default=True, help='uploads numTriNonzeroIntAmbiguity.h5')
    parser.add_argument('--delta-lat', dest='delta_lat', default=0.1, type=float, help='delta to add to the latitude of minsar.aoi, default is 0.1')
    parser.add_argument('--delta-lon', dest='delta_lon', default=0.1, type=float, help='delta to add to the longitude of minsar.aoi, default is 0.1')
    parser.add_argument('--download-node', dest='download_node', choices=['login', 'job'], default='job', help='login: pack_bursts.sh packs on this node; job: as jobs (default)')
    parser.add_argument('--exclude-season', dest='exclude_season', type=str,
                             help='exclude recurring MMDD-MMDD window from ASF results, e.g. 1005-0320')

    inps = parser.parse_args()
    inps = putils.create_or_update_template(inps)

    return inps


###############################################
NISAR_DOWNLOAD_DIRS = {'GUNW': 'interferograms'}


def write_nisar_download_script(dataset_template, ssaraopt):
    """Write download_gunw.sh: NISAR products come ready-made from the ASF."""
    level = str(search_option(dataset_template.options, 'processingLevel', 'GUNW')).strip().upper()
    if level in ('AUTO', 'NONE', ''):
        level = 'GUNW'
    if level not in NISAR_DOWNLOAD_DIRS:
        raise ValueError(f"asf.processingLevel = {level} is not supported for NISAR ({' / '.join(NISAR_DOWNLOAD_DIRS)})")
    download_dir = NISAR_DOWNLOAD_DIRS[level]
    download_line = _join_cmd(['asf_download.sh', f'--processingLevel={level}'] + ssaraopt + [f'--dir={download_dir}', '--download'])
    script = f'download_{level.lower()}.sh'
    with open(script, 'w') as f:
        f.write("#!/usr/bin/env bash\n")
        f.write("set -e\n")
        f.write(download_line + '\n')
    os.chmod(script, 0o755)


###############################################
def generate_download_command(template,inps):
    """ generate ssara download options to use """

    dataset_template = Template(template)
    dataset_template.options.update(pathObj.correct_for_ssara_date_format(dataset_template.options))
    template_exclude_season = search_option(dataset_template.options, 'excludeSeason')
    if template_exclude_season:
        template_exclude_season = template_exclude_season.strip().strip("'\"")
    effective_exclude_season = inps.exclude_season if inps.exclude_season else template_exclude_season

    ssaraopt_string, ssaraopt_dict = dataset_template.generate_ssaraopt_string()
    ssaraopt = shlex.split(ssaraopt_string)
    if 'end' not in ssaraopt_dict:
        ssaraopt_dict['end'] = '2099-12-31'

    if any(option.startswith(search_key(dataset_template.options, 'intersectsWith')) for option in dataset_template.get_options()):
       intersects_string = f"--intersectsWith={ssaraopt_dict['intersectsWith']}"
    else:
       intersects_string = putils.generate_intersects_string(dataset_template, delta_lat=inps.delta_lat, delta_lon=inps.delta_lon)
       ssaraopt.insert(2, intersects_string)

    extent_str, extent_list = putils.convert_intersects_string_to_extent_string(intersects_string)
    print(f"New intersectsWith string using delta_lat, delta_lon: {inps.delta_lat},{inps.delta_lon}: ", intersects_string)
    print(f'New extent string: ', extent_str)

    def _to_iso_date(ymd):
        """Convert YYYYMMDD to YYYY-MM-DD if needed."""
        s = str(ymd).strip()
        if len(s) == 8 and s.isdigit():
            return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
        return s

    if putils.is_nisar_template(dataset_template.get_options()):
        write_nisar_download_script(dataset_template, ssaraopt)
        return

    is_alos2 = putils.is_alos2_template(dataset_template.get_options())

    # create download_ssara_bash.cmd (one line per collection when multiple collections)
    raw_collections = search_option(dataset_template.options, 'collectionName', '').strip("'\"")
    collection_names = [c.strip() for c in raw_collections.split(',') if c.strip()]

    if is_alos2:
        pass
    elif len(collection_names) > 1:
        # Build base options from ssaraopt_dict to avoid shlex.split corrupting
        # comma-containing collectionName (e.g. "TSX A, TSX B" -> stray token in output)
        def _v(k, default=''):
            return ssaraopt_dict.get(k, default).strip().strip("'\"") or default

        base_ssaraopt = [f"--relativeOrbit={_v('relativeOrbit')}"]
        if 'platform' in ssaraopt_dict:
            base_ssaraopt.append(f"--platform={_v('platform')}")
        base_ssaraopt.append(intersects_string)
        if 'beamMode' in ssaraopt_dict:
            base_ssaraopt.append(f"--beamMode={_v('beamMode')}")
        if 'beamSwath' in ssaraopt_dict:
            base_ssaraopt.append(f"--beamSwath={_v('beamSwath')}")
        if 'frame' in ssaraopt_dict:
            base_ssaraopt.append(f"--frame={_v('frame')}")
        base_ssaraopt.append(f"--start={_v('start')}")
        base_ssaraopt.append(f"--end={_v('end')}")
        base_ssaraopt.append(f"--parallel={_v('parallel') or '6'}")
        with open('download_ssara_bash.cmd', 'w') as f:
            for name in collection_names:
                opt = base_ssaraopt + [f'--collectionName="{name}"']
                f.write(_join_cmd(['ssara_federated_query.bash'] + opt) + '\n')
        with open('download_ssara_python.cmd', 'w') as f:
            for name in collection_names:
                opt = base_ssaraopt + [f'--collectionName="{name}"']
                f.write(_join_cmd(['ssara_federated_query.py'] + opt + ['--maxResults=20000', '--asfResponseTimeout=300', '--kml', '--print', '--download']) + '\n')
    else:
        ssara_slc_download_cmd_bash = ['ssara_federated_query.bash'] + ssaraopt
        ssara_slc_download_cmd_python = ['ssara_federated_query.py'] + ssaraopt + ['--maxResults=20000', '--asfResponseTimeout=300', '--kml', '--print', '--download']
        with open('download_ssara_bash.cmd', 'w') as f:
            f.write(_join_cmd(ssara_slc_download_cmd_bash) + '\n')
        with open('download_ssara_python.cmd', 'w') as f:
            f.write(_join_cmd(ssara_slc_download_cmd_python) + '\n')

    # Full SLCs go to SLC/; burst products (burst2safe, burst2stack) go to BURST/.
    slc_dir = 'SLC'
    burst_dir = 'BURST'

    # create download_slc.sh (slc method; ALOS-2 uses L1.1 archives in SLC_ORIG)
    asf_ssaraopt = _expand_platform_args(ssaraopt)
    if is_alos2:
        if not any(arg.startswith('--frame=') for arg in asf_ssaraopt):
            asf_ssaraopt.append('--first-covering-frame')
        product_level = '1.1'
        asf_download_dir = 'SLC_ORIG'
    else:
        product_level = 'SLC'
        asf_download_dir = slc_dir
    asf_slc_download_cmd = ['asf_search_args.py', f'--processingLevel={product_level}'] + asf_ssaraopt + [f'--dir={asf_download_dir}', '--print', '--download']
    if effective_exclude_season:
        asf_slc_download_cmd.append(f"--exclude-season={effective_exclude_season}")
    with open('download_slc.sh', 'w') as f:
        download_args = [arg for arg in asf_slc_download_cmd if arg != '--print']
        if is_alos2:
            download_line = _join_cmd(download_args)
        else:
            # --timing: restartable download, speed per file in SLC/download_timing.txt
            download_line = _join_cmd(['asf_download.sh'] + download_args[1:] + ['--timing'])
        f.write("#!/usr/bin/env bash\n")
        f.write(download_line + '\n')
        f.write(f"check_download.py $PWD/{asf_download_dir} --delete\n")
        f.write(download_line + '\n')

    # create download_slc_unpack.sh (slc method of ALOS-2: each granule is unpacked as soon as it is
    # downloaded; restartable, see minsar/utils/granule_pipeline.py)
    if is_alos2:
        unpack_cmd = f'uncompress_and_rename_data.py {{}} --output-dir {slc_dir} --alos-stack'
        with open('download_slc_unpack.sh', 'w') as f:
            f.write("#!/usr/bin/env bash\n")
            f.write("set -e\n")
            f.write(download_line + f" --post-download-cmd '{unpack_cmd}'\n")
        os.chmod('download_slc_unpack.sh', 0o755)
    #with open('download_slc.cmd', 'w') as f:
    #    f.write(' '.join(asf_slc_download_cmd) + '\n')

    # create download_burst2safe.sh (burst2safe method: download only, listing + two download runs)
    asf_burst_download_opts = ['--processingLevel=BURST'] + asf_ssaraopt + [f'--dir={burst_dir}']
    if effective_exclude_season:
        asf_burst_download_opts.append(f"--exclude-season={effective_exclude_season}")
    rel_orbit = search_option(dataset_template.options, 'relativeOrbit', '')
    start_date = _to_iso_date(search_option(dataset_template.options, 'startDate', '2000-01-01'))
    end_date = _to_iso_date(search_option(dataset_template.options, 'endDate', '2099-12-31'))
    extent_args = ' '.join(str(x) for x in extent_list)  # W S E N (lon lat lon lat)
    with open('download_burst2safe.sh', 'w') as f:
        f.write(f"#!/usr/bin/env bash\n")
        f.write(f"mkdir -p {burst_dir}\n")
        f.write(f"set -e\n")
        f.write(_join_cmd(['asf_download.sh'] + asf_burst_download_opts + ['--print', f'>{burst_dir}/asf_burst_listing.txt']) + '\n')
        f.write(_join_cmd(['asf_download.sh'] + asf_burst_download_opts + ['--download', '2>burst2safe_download1.e']) + '\n')
        f.write(_join_cmd(['asf_download.sh'] + asf_burst_download_opts + ['--download', '2>burst2safe_download2.e']) + '\n')

    # create pack_bursts.sh (burst2safe jobfile, run_workflow, check, rerun timeouts)
    with open('pack_bursts.sh', 'w') as f:
        f.write("#!/usr/bin/env bash\n")
        f.write("set -e\n")
        f.write(' '.join(['bursts_to_burst2safe_jobfile.py', burst_dir]) + '\n')
        backend_opt = ['--backend', 'local'] if inps.download_node == 'login' else []
        f.write(' '.join(['run_workflow.bash', '--jobfile', f'{inps.work_dir}/{burst_dir}/run_01_burst2safe', '--no-check-job-outputs'] + backend_opt) + '\n')
        f.write(' '.join(['check_burst2safe_job_outputs.py', burst_dir]) + '\n')
        f.write(f"if [[ -s {burst_dir}/run_01_burst2safe_timeout_0 ]]; then\n")
        f.write(f"    rerun_burst2safe.sh {burst_dir}/run_01_burst2safe_timeout_0.job\n")
        f.write("fi\n")
        f.write(f"# Need to convert to scripts/pack_bursts.bash {burst_dir}\n")

    # create burst2stack_cmd.sh (burst2stack single-command; used by burst_download.bash)
    with open('burst2stack_cmd.sh', 'w') as f:
        f.write("#!/usr/bin/env bash\n")
        f.write("set -e\n")
        f.write(f"mkdir -p {burst_dir}\n")
        f.write(f"cd {burst_dir}\n")
        f.write("burst2stack --rel-orbit " + str(rel_orbit) + " --start-date " + start_date + " --end-date " + end_date + " --extent " + extent_args + "\n")
        f.write("cd -\n")
    os.chmod('burst2stack_cmd.sh', 0o755)

    # create download_burst2stack.sh (burst_download.bash for burst2stack / standalone mode)
    polygon_val = ssaraopt_dict.get('intersectsWith', '').strip("'\"")
    if not polygon_val:
        # intersects_string from generate_intersects_string: --intersectsWith='Polygon(...)'
        match = re.search(r"--intersectsWith=['\"]([^'\"]+)['\"]", str(intersects_string))
        if match:
            polygon_val = match.group(1)
    burst_download_cmd = (
        f"burst_download.bash --relativeOrbit {rel_orbit} "
        f"--intersectsWith='{polygon_val}' "
        f"--start-date {start_date} --end-date {end_date} "
        f"--dir {burst_dir}"
    )
    if effective_exclude_season:
        burst_download_cmd += f" --exclude-season {effective_exclude_season}"
    if putils.is_sentinel1_tops(dataset_template.options) and putils.tops_subswath_list(dataset_template.options) is not None:
        south, north, west, east = putils.get_minsar_aoi(dataset_template.options)
        burst_download_cmd += f" --aoi {south}:{north},{west}:{east}"
    with open('download_burst2stack.sh', 'w') as f:
        f.write("#!/usr/bin/env bash\n")
        f.write("set -e\n")
        f.write(burst_download_cmd + "\n")
    os.chmod('download_burst2stack.sh', 0o755)

    os.chmod('download_slc.sh', 0o755)
    os.chmod('download_burst2safe.sh', 0o755)
    os.chmod('pack_bursts.sh', 0o755)

    return

###############################################
def main(iargs=None):

    # parse
    inps = create_parser()

    if not iargs is None:
        input_arguments = iargs
    else:
        input_arguments = sys.argv[1::]

    message_rsmas.log(inps.work_dir, os.path.basename(__file__) + ' ' + ' '.join(input_arguments))

    generate_download_command(inps.custom_template_file,inps)

    return None

###############################################
if __name__ == "__main__":
    main()
