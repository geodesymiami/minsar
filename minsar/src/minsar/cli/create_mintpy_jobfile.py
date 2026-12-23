#!/usr/bin/env python3
########################
# Author: Falk Amelung
#######################

import os
import sys
import argparse
from pathlib import Path


DESCRIPTION = ("""Creates jobfile to run smallbaselineApp.py""")
EXAMPLE = """example:
    create_mintpy_jobfile.py $SAMPLESDIR/unittestGalapagosSenDT128.template mintpy
"""


###########################################################################################
def create_parser(iargs=None):

    default_queuename = os.environ.get("QUEUENAME")

    parser = argparse.ArgumentParser(description=DESCRIPTION, epilog=EXAMPLE, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument('custom_template_file', help='template file\n')
    parser.add_argument('processing_dir', help='Processing directory')

    parser.add_argument("--queue", dest="queue", metavar="QUEUE", default=default_queuename, help="Name of queue to submit job to")
    parser.add_argument('--walltime', dest='wall_time', metavar="WALLTIME (HH:MM:SS)", help='walltime for submitting the script as a job')

    inps = parser.parse_args(args=iargs)
    return inps


def seed_mintpy_plot(custom_template_file, processing_dir):
    """Write mintpy.plot into {processing_dir}/smallbaselineApp.cfg if the custom template omits it.

    The value comes from the download date span. smallbaselineApp.py keeps work-dir cfg
    values for keys the custom template does not set, so the $TE template is used as-is.
    """
    from minsar.utils.ssaraopt_to_mintpy_plot import (
        mintpy_plot_from_ssaraopt_span,
        read_template_option,
        template_has_explicit_mintpy_plot,
    )

    content = Path(custom_template_file).read_text()
    if template_has_explicit_mintpy_plot(content):
        return
    if read_template_option(content, "mintpy.plot"):
        # Any value in the custom template overrides the one seeded into smallbaselineApp.cfg.
        sys.exit(f"ERROR: {custom_template_file}: mintpy.plot must be yes or no, or left out "
                 "to set it from the download date span")

    from mintpy.smallbaselineApp import get_the_latest_default_template_file
    from mintpy.utils import utils as ut

    start = read_template_option(content, "asf.startDate") or read_template_option(content, "ssaraopt.startDate")
    end = read_template_option(content, "asf.endDate") or read_template_option(content, "ssaraopt.endDate")
    plot_val = mintpy_plot_from_ssaraopt_span(start, end)
    Path(processing_dir).mkdir(parents=True, exist_ok=True)
    cfg_file = get_the_latest_default_template_file(os.path.abspath(processing_dir))
    ut.update_template_file(cfg_file, {"mintpy.plot": plot_val})
    print(f"WARNING: {custom_template_file} omits mintpy.plot; set mintpy.plot = {plot_val} "
          f"from the download date span in {cfg_file}", file=sys.stderr)


def hdfeos5_disabled(template_file):
    """True when the template sets mintpy.save.hdfEos5 = no; the attribute check exists only for save_hdfeos5.py."""
    from minsar.utils.ssaraopt_to_mintpy_plot import read_template_option

    return (read_template_option(Path(template_file).read_text(), "mintpy.save.hdfEos5") or "").lower() == "no"


def loads_nisar(template_file):
    """True when mintpy.load.processor = nisar; that loader ignores mintpy.multilook.*."""
    from minsar.utils.ssaraopt_to_mintpy_plot import read_template_option

    return (read_template_option(Path(template_file).read_text(), "mintpy.load.processor") or "").lower() == "nisar"


def repairs_ionosphere(template_file):
    """True when mintpy.ionosphericDelay.repairDate12 lists pairs."""
    from minsar.utils.nisar_iono_repair import KEY, template_pairs

    return bool(template_pairs(Path(template_file).read_text(), KEY))


def build_job_commands(template_file, processing_dir):
    """Build shell command lines for the smallbaseline_wrapper job body."""
    command = []
    command.append(f"check_timeseries_file.bash --dir {processing_dir}")
    # Trailing && chains to the last line so the job ends with the first failure's status;
    # unlike `|| exit 1`, a pasted line does not close an interactive shell.
    command.append(f"smallbaselineApp.py {template_file} --dir {processing_dir} --dostep load_data &&")
    after_load = ""
    nisar = loads_nisar(template_file)
    if nisar:
        command.append(f"multilook_mintpy_inputs.py {processing_dir} --template {template_file} &&")
        if repairs_ionosphere(template_file):
            command.append(f"nisar_iono_repair.py {processing_dir} --template {template_file} &&")
        # a second load_data would write the full-resolution stacks again
        after_load = " --start modify_network"
    if not hdfeos5_disabled(template_file) and not nisar:
        command.append(f"add_missing_attributes.py --check --template {template_file} {processing_dir}/inputs/ifgramStack.h5 &&")
    # Weather data download runs during the inversion; wait keeps correct_troposphere off half-written files.
    command.append(f"{{ download_weather_data.py {processing_dir} > {processing_dir}/download_weather_data.log 2>&1 & }} &&")
    command.append(f"smallbaselineApp.py {template_file} --dir {processing_dir}{after_load} --end correct_ionosphere &&")
    # Status 3: no weather file at all, where MintPy would stop on a division by zero.
    command.append(f"{{ wait $!; [[ $? -ne 3 ]] || {{ grep '^Error' {processing_dir}/download_weather_data.log >&2; false; }}; }} &&")
    if nisar:
        # MintPy's hdfeos5 step cannot write the UTM grid of the GUNWs
        command.append(f"smallbaselineApp.py {template_file} --dir {processing_dir} --start correct_troposphere --end google_earth &&")
        if not hdfeos5_disabled(template_file):
            command.append(f"mintpy_utm2he5.py {processing_dir} --template {template_file} &&")
    else:
        command.append(f"smallbaselineApp.py {template_file} --dir {processing_dir} --start correct_troposphere &&")
    # Script reads mintpy.plot from smallbaselineApp.cfg and skips when full plotting is on.
    command.append(
        f"plot_mintpy_summary_pngs.py --dir {processing_dir} -t smallbaselineApp.cfg &&"
    )
    command.append(f"create_html.py {processing_dir}/pic")
    return command


def main(iargs=None):

    if iargs is not None:
        input_arguments = iargs
    else:
        input_arguments = sys.argv[1:]

    inps = create_parser(input_arguments)
    inps.work_dir = os.getcwd()

    from minsar.objects import message_rsmas
    from minsar.job_submission import JOB_SUBMIT

    message_rsmas.log(inps.work_dir, os.path.basename(__file__) + ' ' + ' '.join(input_arguments))

    seed_mintpy_plot(inps.custom_template_file, inps.processing_dir)
    command = build_job_commands(inps.custom_template_file, inps.processing_dir)

    # Join the list into a string with linefeeds
    final_command = ['\n'.join(command)]

    # create job file
    job_name = 'smallbaseline_wrapper'
    job_file_name = job_name

    inps.num_data = 1
    job_obj = JOB_SUBMIT(inps)
    job_obj.get_memory_walltime(job_name="smallbaseline_wrapper", job_type='script')
    job_obj.submit_script(job_name, job_file_name, final_command, writeOnly='True')
    print('jobfile created: ', job_file_name + '.job')

    return


###########################################################################################

if __name__ == "__main__":
    main()
