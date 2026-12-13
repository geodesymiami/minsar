#!/usr/bin/env python3
# Author: Sara Mirzaee, Joshua Zahner

"""
Functions related to batch job submission.
Should be run with a file containing jobs to submit as a batch.
Optional parameters for job submission are, --memory, --walltime, and --queuename.
Generates job scripts, runs them, and waits for output files to be written before exiting.


This script has functions to support submitting two different job types: a script as a job or a batch file consisting of
multiple parallel tasks. submitting a script as a job is done calling the function: submit_script
However submitting a batch file (calling submit_batch_jobs) can be done in 5 different ways with or without launcher.
Two environmental variables have to be set: JOB_SUBMISSION_SCHEME and QUEUENAME  (set in '~/accounts/platforms_defaults.bash')
QUEUENAME has defaults based on platforms. comment/uncomment or introduce a new one
JOB_SUBMISSION_SCHEME: it can have one of these options:

singleTask                     ---> submit each task of a batch file separately in a job
multiTask_singleNode           ---> distribute tasks of a batch file into jobs with one node
multiTask_multiNode            ---> submit tasks of a batch file in one job with required number of nodes
launcher_multiTask_singleNode  ---> distribute tasks of a batch file into jobs with one node, submit with launcher
launcher_multiTask_multiNode   ---> submit tasks of a batch file in one job with required number of nodes using launcher
singleJob_singleNode           ---> the whole run is one job on one node (--single-node); one job file per step, run on the node
                                    with LAUNCHER_PPN tasks at once, sized for the cores and memory of the node

"""

import os
import sys
import stat
import subprocess
import argparse
import time
import glob
import numpy as np
import math
import textwrap
from minsar.objects import message_rsmas
from minsar.objects.auto_defaults import queue_config_file, supported_platforms
import warnings
import minsar.utils.process_utilities as putils
from minsar.utils import memory_units
from minsar.utils.node_resources import node_resources
from datetime import datetime
import re

SINGLE_NODE_SCHEME = 'singleJob_singleNode'

warnings.filterwarnings("ignore", category=FutureWarning)


def create_argument_parser():
    """
    Creates an argument parser for parsing parameters for batch job submission.
    Required parameter: file to batch create
    Optional parameters: template file, memory, walltime, and queue name
    :return: ArgumentParser object for parsing command line batch job submission
    """
    job_scheme_help = """
Environment (JOB_SUBMISSION_SCHEME, QUEUENAME set in ~/accounts/platforms_defaults.bash):

  JOB_SUBMISSION_SCHEME options:
    singleTask                   Submit each task of a batch file separately in a job
    multiTask_singleNode         Distribute tasks into jobs with one node
    multiTask_multiNode          Submit tasks in one job with required number of nodes
    launcher_multiTask_singleNode  Distribute tasks into jobs with one node, submit with launcher
    launcher_multiTask_multiNode   Submit tasks in one job with required nodes using launcher
    singleJob_singleNode           Whole run is one job on one node (--single-node); step job files give the tasks at once
"""
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter, epilog=job_scheme_help)

    group = parser.add_argument_group("Input File", "File/Dataset to display")
    group.add_argument("file", type=str, help="The file to batch create")
    group.add_argument('--template', dest='custom_template_file', type=str,
                         metavar='template file', help='custom template with option settings.\n')
    group.add_argument("--memory", dest="memory", metavar="MEMORY (KB)",
                       help="Amount of memory to allocate, specified in kilobytes")
    group.add_argument("--walltime", dest="wall_time", metavar="WALLTIME (HH:MM)",
                       help="Amount of wall time to use, in HH:MM format")
    group.add_argument("--queue", dest="queue", metavar="QUEUE", help="Name of queue to submit job to")
    group.add_argument("--outdir", dest="out_dir", default='run_files', metavar="OUTDIR",
                       help="output directory for run files")
    group.add_argument('--numMemoryUnits', dest='num_memory_units', type=int, metavar='number of memory units',
                            help='number of memory units to calculate walltime, for ISCE workflow:number of bursts, for Miaplpy workflow:number of patches')
    group.add_argument('--numData', dest='num_data', type=int, default=1, metavar='number of data',
                       help='number of data (interferogram or slc) to calculate walltime')
    group.add_argument('--distribute', dest='distribute', type=str, nargs='+', default=None,
                       help='Files to be copied to /tmp')
    group.add_argument('--writeonly', dest='writeonly', action='store_true', help='Write job files without submitting')
    group.add_argument('--remora', dest='remora', action='store_true', help='use remora to get job information')
    group.add_argument('--tmp', dest='copy_to_tmp', action='store_true', help='write to run_files_tmp/ directory')

    return parser


def parse_arguments(args):
    """
    Parses command line arguments into namespace.
    :param args: Arguments to parse
    :return: Namespace with submission parameters (from command line arguments or defaults)
    """
    parser = create_argument_parser()
    job_params = parser.parse_args(args)

    try:
        scratch_dir = os.getenv('SCRATCHDIR')
    except:
        scratch_dir = os.getcwd()

    job_params.file = os.path.abspath(job_params.file)
    job_params.work_dir = os.path.join(scratch_dir,
                                       job_params.file.rsplit(os.path.basename(scratch_dir))[1].split('/')[1])

    # 9/22  I don't remember why this was commented out
    #if job_params.copy_to_tmp:
    #    job_params.out_dir = job_params.out_dir + "_tmp"

    if 'run_files' in job_params.out_dir:
        job_params.out_dir = os.path.join(job_params.work_dir, job_params.out_dir)

    return job_params

class JOB_SUBMIT:
    """
        A class representing the job submission object
    """

    def __init__(self, inps):
        for k in inps.__dict__.keys():
            setattr(self, k, inps.__dict__[k])

        if 'prefix' in inps and inps.prefix == 'stripmap':
            self.stack_path = os.path.join(os.getenv('ISCE_STACK'), 'stripmapStack')
            self.prefix = 'stripmap'
        else:
            self.stack_path = os.path.join(os.getenv('ISCE_STACK'), 'topsStack')
            self.prefix = 'tops'

        self.submission_scheme, self.platform_name, self.scheduler, self.queue_name, \
        self.number_of_cores_per_node, self.number_of_threads_per_core, self.max_jobs_pu, \
        self.max_memory_per_node, self.wall_time_factor, self.max_submit, \
        self.max_nodes_per_job = set_job_queue_values(inps)
        if self.submission_scheme == SINGLE_NODE_SCHEME:
            self.queue = self.queue_name    # on a node: the node's queue, not the one asked for
        self.number_of_parallel_tasks_per_node = 1

        if not 'num_memory_units' in inps or not inps.num_memory_units:
            self.num_memory_units = None
        if not 'wall_time' in inps or not inps.wall_time:
            self.wall_time = None
        if not 'memory' in inps or not inps.memory:
            self.memory = None
        if not 'queue' in inps or not inps.queue:
            self.queue = self.queue_name
        if not 'out_dir' in inps:
            self.out_dir = '.'
        if not 'remora' in inps:
            self.remora = None
        if not 'copy_to_tmp' in inps:
            self.copy_to_tmp = None
        self.num_data = inps.num_data

        self.default_memory = None
        self.memory_tasks_per_node = None
        self.default_wall_time = None
        self.default_num_threads = None
        if not 'reserve_node' in inps or not inps.reserve_node:
            self.reserve_node = 1

        self.email_notif = True
        self.job_files = []

        try:
            dem_file = glob.glob(self.work_dir + '/DEM/*.dem')[0]
            inps.template[inps.prefix + 'Stack.demDir'] = os.path.dirname(dem_file)
        except:
            if hasattr(inps, "template") and inps.template:         # FA 10/25: hack to silence error message "DEM does not exist" in create_insarmaps_jobfile.py
                print('DEM does not exist in {}'.format(self.work_dir + '/DEM'))
            else:
                pass


        self.inps = inps

    def submit_script(self, job_name, job_file_name, argv, email_notif=None, writeOnly='False'):
        """
        Submits a single script as a job. (compare to submit_batch_jobs for several tasks given in run_file)
        :param job_name: Name of job.
        :param job_file_name: Name of job file.
        :param argv: Command line arguments for running job.
        :param email_notif: If email notifications should be on or not. Defaults to true.
        :return job number of the script that was submitted
        """
        if not os.path.isdir(self.work_dir):
            if os.path.isfile(self.work_dir):
                os.remove(self.work_dir)
            os.makedirs(self.work_dir)

        if not email_notif is None:
            self.email_notif = email_notif

        #command_line = os.path.basename(argv[0]) + " "                           # 10/21 FA: removed so that can add clean_mintpy_dir.bash prefix
        command_line = " ".join(flag for flag in argv[0:] if flag != "--submit")

        self.get_memory_walltime(job_file_name, job_type='script')

        self.job_files = [os.path.join(self.work_dir, "{0}.job".format(job_file_name))]

        self.write_single_job_file(job_name, job_file_name, command_line, work_dir=self.work_dir,
                                   number_of_nodes=self.reserve_node)
        if writeOnly == 'False':
            self.submit_and_check_job_status(self.job_files, work_dir=self.work_dir, wait_flag=False)

        return

    def write_batch_jobs(self, batch_file=None, email_notif=None, distribute=None, num_cores_per_task=None):
        """
        creates jobs based on scheduler
        :param batch_file: batch job name
        :param email_notif: If email notifications should be on or not. Defaults to true.
        :return: True if running on a cluster
        """

        if batch_file is None:
            batch_file = self.file

        if not email_notif is None:
            self.email_notif = email_notif

        self.job_files = []

        if self.platform_name in supported_platforms:
            #print('\nWorking on a {} machine ...\n'.format(self.scheduler))

            # stripmap stacks without memory_units.txt: assume the size of 8 bursts
            if self.prefix == 'stripmap' and not os.path.isfile(os.path.join(self.project_dir_of(batch_file), memory_units.MEMORY_UNITS_FILE)):
               self.num_memory_units = 8

            self.get_memory_walltime(batch_file, job_type='batch')

            if hasattr(self, "custom_template_file"):
                log_args = 'job_submission.py --template {t} {a} --outdir {b} ' \
                       '--numMemoryUnits {c} --writeonly'.format(t=self.custom_template_file,
                                                            a=batch_file, b=self.out_dir,
                                                            c=self.num_memory_units)
            else:
                log_args = 'job_submission.py {a} --outdir {b} ' \
                       '--numMemoryUnits {c} --writeonly'.format(a=batch_file, b=self.out_dir,
                                                            c=self.num_memory_units)

            if self.remora:
               print("remora is set")
               log_args += ' --remora'

            if self.copy_to_tmp:
                log_args += ' --tmp'

            if not distribute is None:
                log_args += ' --distribute' # {}'.format(distribute)
                if isinstance(distribute, list):
                    for item in distribute:
                        log_args += ' {}'.format(item)
                else:
                    log_args += ' {}'.format(distribute)

            message_rsmas.log(self.work_dir, log_args)

            with open(batch_file, 'r') as f:
                tasks = f.readlines()
                number_of_tasks = len(tasks)

            # num_cores_per_task set by callers (e.g. miaplpy run_02 phase_linking, concatenate_patches, unwrap_ifgram): nodes from tasks * cores_per_task.
            if num_cores_per_task is not None:
                self.number_of_parallel_tasks_per_node = self.number_of_cores_per_node // num_cores_per_task
                number_of_nodes = int(np.ceil(number_of_tasks * float(num_cores_per_task) / (
                        self.number_of_cores_per_node * self.number_of_threads_per_core)))
            else:
                number_of_nodes = int(np.ceil(number_of_tasks * float(self.default_num_threads) / (
                        self.number_of_cores_per_node * self.number_of_threads_per_core)))

            if 'singleTask' in self.submission_scheme:

                self.write_batch_singletask_jobs(batch_file, number_of_nodes, distribute=distribute)

            elif 'multiTask_multiNode' in self.submission_scheme or self.submission_scheme == SINGLE_NODE_SCHEME:

                if self.submission_scheme == SINGLE_NODE_SCHEME:
                    number_of_nodes = 1    # one job file per step: the recipe (LAUNCHER_PPN, OMP_NUM_THREADS) of the local runner

                if num_cores_per_task is None:
                    nthreads = int(self.default_num_threads) or 1
                    self.number_of_parallel_tasks_per_node = self.number_of_cores_per_node // nthreads
                    if self.memory_tasks_per_node:
                        self.number_of_parallel_tasks_per_node = max(1, min(self.number_of_parallel_tasks_per_node, self.memory_tasks_per_node))
                        if self.submission_scheme != SINGLE_NODE_SCHEME:
                            number_of_nodes = int(np.ceil(number_of_tasks / self.number_of_parallel_tasks_per_node))
                self.split_multi_node_jobs(batch_file, tasks, number_of_nodes, distribute=distribute,
                                           num_cores_per_task=num_cores_per_task)

            elif 'multiTask_singleNode' in self.submission_scheme:

                self.split_jobs(batch_file, tasks, number_of_nodes, distribute=distribute,
                                num_cores_per_task=num_cores_per_task)

        return

    def submit_batch_jobs(self, batch_file=None):
        """
        submit jobs based on scheduler
        :param batch_file: batch job name
        :param email_notif: If email notifications should be on or not. Defaults to true.
        :return: True if running on a cluster
        """

        if len(self.job_files) > 0:
            self.submit_and_check_job_status(self.job_files, work_dir=self.out_dir)

            return True

        else:
            print('\nWorking on a single machine ...\n')
            system_path = os.getenv('PATH')
            with open(batch_file, 'r') as f:
                command_lines = f.readlines()
                if self.prefix == 'stripmap':
                    cmd = 'export PATH=$ISCE_STACK/stripmapStack:$PATH; '
                else:
                    cmd = 'export PATH=$ISCE_STACK/topsStack:$PATH; '
                for command_line in command_lines:
                    os.system(cmd + command_line)
                    os.environ['PATH'] = system_path

            return False

    def get_num_active_jobs_in_queue(self):
        """
        Get the number of active jobs (running or pending) in the current queue.
        :return: Number of active jobs
        """
        if self.scheduler == 'SLURM':
            try:
                # Count jobs with running or pending status for this user and queue
                command = "squeue -u $USER -h -t running,pending -r -p {} | wc -l".format(self.queue)
                output = subprocess.check_output(command, stderr=subprocess.STDOUT, shell=True)
                num_jobs = int(output.decode("utf-8").strip())
                return num_jobs
            except subprocess.CalledProcessError:
                # If command fails, return 0 to allow submission
                return 0
        else:
            # For non-SLURM schedulers, don't check (return 0 to allow submission)
            return 0

    def submit_single_job(self, job_file_name, work_dir):
        """
        Submit a single job (to bsub or qsub). Used by submit_jobs_individually and submit_job_with_launcher and submit_script.
        :param job_file_name: Name of job file to submit.
        :return: Job number of submission
        """
        job_num_exists = True
        # use bsub or qsub to submit based on scheduler
        if self.scheduler == "LSF":
            command = "bsub < " + os.path.join(work_dir, job_file_name)
        elif self.scheduler == "PBS":
            command = "qsub < " + os.path.join(work_dir, job_file_name)
        elif self.scheduler == 'SLURM':
            hostname = subprocess.Popen("hostname", shell=True, stdout=subprocess.PIPE).stdout.read().decode("utf-8")
            if hostname.startswith('login') or hostname.startswith('comet'):
                command = "sbatch {}".format(os.path.join(work_dir, job_file_name))
            else:
                # In case we are in compute note, only one job allowed at a time
                command = "{}".format(os.path.join(work_dir, job_file_name))
                job_num_exists = False
        else:
            raise Exception("ERROR: scheduler {0} not supported".format(self.scheduler))

        # Wait if the queue is full (only for SLURM scheduler)
        if self.scheduler == 'SLURM' and hasattr(self, 'max_submit') and self.max_submit:
            while True:
                num_active_jobs = self.get_num_active_jobs_in_queue()
                if num_active_jobs < self.max_submit:
                    break
                print(f"Queue {self.queue} is full ({num_active_jobs}/{self.max_submit} jobs). Waiting 30 seconds...")
                time.sleep(30)

        try:
            output_job = subprocess.check_output(command, stderr=subprocess.STDOUT, shell=True)
        except subprocess.CalledProcessError as exc:
            detail = exc.output.decode('utf-8', errors='replace').strip()
            if detail:
                print(detail, file=sys.stderr)
            raise

        if job_num_exists:
            # job_number = re.findall('\d+', output_job.decode("utf-8"))
            # job_number = str(max([int(x) for x in job_number]))            # FA 4/2024: previous code seemed to work when job_number is highest number
            job_number = re.findall('\d+', output_job.decode("utf-8"))[-1]
        else:
            job_number = 'None'

        return job_number

    def write_single_job_file(self, job_name, job_file_name, command_line, work_dir=None, number_of_nodes=1, distribute=None):
        """
        Writes a job file for a single job.
        :param job_name: Name of job.
        :param job_file_name: Name of job file.
        :param command_line: Command line containing process to run.
        :param work_dir: working or output directory
        """

        hostname = subprocess.Popen("hostname", shell=True, stdout=subprocess.PIPE).stdout.read().decode("utf-8")

        # get lines to write in job file
        job_file_lines = self.get_job_file_lines(job_name, job_file_name, work_dir=work_dir,
                                                 number_of_nodes=number_of_nodes)
        job_file_lines.append("\nfree\n")

        if self.scheduler == 'SLURM':
            job_file_lines = self.add_slurm_commands(job_file_lines, job_file_name, hostname, distribute=distribute)

        if self.remora:
            job_file_lines.append('\nmodule load remora')
            job_file_lines.append("\nremora " + command_line + "\n")
        else:
            job_file_lines.append("\n" + command_line + "\n")


        # write lines to .job file
        job_file_name = "{0}.job".format(job_file_name)
        with open(os.path.join(work_dir, job_file_name), "w+") as job_file:
            job_file.writelines(job_file_lines)

        return

    def write_batch_singletask_jobs(self, batch_file, number_of_nodes=1, distribute=None):
        """
        Iterates through jobs in input file and writes a job file for each job using the specified scheduler. This function
        is used for batch jobs in pegasus (LSF) to split the tasks into multiple jobs
        :param batch_file: File containing batch of jobs for which we are creating job files.
        :return: List of job file names.
        """
        with open(batch_file) as input_file:
            job_list = input_file.readlines()

        for i, command_line in enumerate(job_list):
            job_file_name = os.path.abspath(batch_file).split(os.sep)[-1] + "_" + str(i)
            self.write_single_job_file(job_file_name, job_file_name, command_line, work_dir=os.path.dirname(batch_file),
                                       number_of_nodes=number_of_nodes, distribute=distribute)
            job_file = os.path.dirname(batch_file) + '/' + job_file_name + '.job'
            #self.write_single_job_file(job_file_name, job_file_name, command_line, work_dir=self.out_dir)

        return

    def submit_and_check_job_status(self, job_files, work_dir=None, wait_flag=True):
        """
        Writes a single job file for launcher to submit as array. This is used to submit jobs in slurm or sge where launcher
        is available (compare to submit_jobs_individually used on pegasus with LSF)
        :return:
        :param batch_file: File containing tasks that we are submitting.
        :param work_dir: the directory to check outputs and error files of job
        """

        job_numbers = []
        jobs_out = []
        jobs_err = []

        for job_file_name in job_files:
            os.system('chmod +x {}'.format(os.path.join(work_dir, job_file_name)))
            job_num = self.submit_single_job(job_file_name, work_dir)
            out = os.path.join(work_dir, "{}_{}.o".format(job_file_name.split('.')[0], job_num))
            err = os.path.join(work_dir, "{}_{}.e".format(job_file_name.split('.')[0], job_num))
            job_numbers.append(job_num)
            jobs_out.append(out)
            jobs_err.append(err)

        if wait_flag:
            i = 0
            # SHORT_JOB_COMPLETION_WAITTIME=TRUE/True → 10 sec poll interval
            wait_time_sec = 10 if os.environ.get('SHORT_JOB_COMPLETION_WAITTIME', '').upper() == 'TRUE' else 60
            total_wait_time_min = 0
            time.sleep(2)

            if self.scheduler == 'SLURM':
                rerun_job_files = []
                job_status_file = os.path.join(work_dir, 'job_status')
                for job_number, job_file_name in zip(job_numbers, job_files):
                    if not job_number == 'None':
                        job_stat = 'wait'
                        while job_stat == 'wait':
                            os.system('sacct --format="State" -j {} > {}'.format(job_number, job_status_file))
                            time.sleep(2)
                            with open(job_status_file, 'r') as stat_file:
                                status = stat_file.readlines()
                                if len(status) < 3:
                                    continue
                            if 'PENDING' in status[2] or 'RUNNING' in status[2]:
                                print("Waiting for job {} output file after {} minutes".format(job_file_name,
                                                                                               total_wait_time_min))
                                total_wait_time_min += wait_time_sec / 60
                                time.sleep(wait_time_sec - 2)
                                i += 1
                            elif 'COMPLETED' in status[2]:
                                job_stat = 'complete'
                            elif 'TIMEOUT' in status[2]:
                                job_stat = 'timeout'
                                rerun_job_files.append(job_file_name)
                            else:
                                job_stat = 'failed'
                                raise RuntimeError('Error: {} job was terminated with Error'.format(job_file_name))

                if len(rerun_job_files) > 0:
                   for job_file_name in rerun_job_files:
                       wall_time = putils.extract_walltime_from_job_file(job_file_name)
                       current_queue = putils.extract_queuename_from_job_file(job_file_name)
                       new_wall_time, new_queue = putils.compute_rerun_walltime_and_queue(job_file_name)
                       putils.replace_walltime_in_job_file(job_file_name, new_wall_time)
                       if new_queue is not None:
                           putils.replace_queuename_in_job_file(job_file_name, new_queue)

                       dateStr = datetime.strftime(datetime.now(), '%Y-%m-%d:%H-%M')
                       job_path = os.path.abspath(job_file_name)
                       rerun_line = dateStr + ': re-running: ' + job_path + ': ' + wall_time + ' --> ' + new_wall_time
                       if new_queue is not None and current_queue is not None:
                           rerun_line += '   ' + current_queue + ' --> ' + new_queue
                       rerun_line += '\n'

                       with open(self.out_dir + '/rerun.log', 'a') as rerun:
                          rerun.write(rerun_line)

                   self.submit_and_check_job_status(rerun_job_files, work_dir=self.work_dir)

            else:
                for out, job_file_name in zip(jobs_out, job_files):
                    if not 'None' in out:
                        while not os.path.exists(out):
                            print("Waiting for job {} output file after {} minutes".format(job_file_name, total_wait_time_min))
                            total_wait_time_min += wait_time_sec / 60
                            time.sleep(wait_time_sec)
                            # i += 1

            for job_file_name in job_files:
                error_files = glob.glob(job_file_name.split('.')[0] + '*.e')
                for errfile in error_files:
                    job_exit = [check_words_in_file(errfile, 'Segmentation fault'),
                                check_words_in_file(errfile, 'Aborted'),
                                check_words_in_file(errfile, 'ERROR'),
                                check_words_in_file(errfile, 'Error')]
                    if np.array(job_exit).any():
                        raise RuntimeError('Error terminating job: {}'.format(job_file_name))

        return

    def split_jobs(self, batch_file, tasks, number_of_nodes, distribute=None, num_cores_per_task=None):
        """
        splits the batch file tasks into multiple jobs with one node
        :param batch_file:
        :param tasks:
        :param number_of_nodes: Total number of nodes required for all tasks
        :return:
        """

        number_of_jobs = number_of_nodes
        number_of_nodes_per_job = 1

        max_jobs_pu = self.max_jobs_pu

        if ( "generate_burst_igram" in batch_file or "merge_burst_igram" in batch_file) :
            max_jobs_pu = 100
        # FA 4/2021: we should remove all jobs_per_workflow restrictions as this is done by submit_jobs.bash
        if 'singleNode' in self.submission_scheme:
           max_jobs_pu = 1000
        #while number_of_jobs > int(self.max_jobs_pu):
        while number_of_jobs > int(max_jobs_pu):
            number_of_nodes_per_job = number_of_nodes_per_job + 1
            number_of_jobs = np.ceil(number_of_nodes/number_of_nodes_per_job)

        number_of_parallel_tasks = int(np.ceil(len(tasks) / number_of_jobs))
        number_of_limited_memory_tasks = int(self.max_memory_per_node*number_of_nodes_per_job/self.default_memory)
        #if ( "run_15_filter_coherence" in batch_file) :

        while number_of_limited_memory_tasks < number_of_parallel_tasks:
            #if number_of_jobs < int(self.max_jobs_pu):
            if number_of_jobs < int(max_jobs_pu):
                number_of_jobs += 1
                number_of_parallel_tasks = int(np.ceil(len(tasks) / number_of_jobs))
            else:
                break

        while number_of_limited_memory_tasks < number_of_parallel_tasks:
            number_of_nodes_per_job = number_of_nodes_per_job + 1
            number_of_limited_memory_tasks = int(self.max_memory_per_node * number_of_nodes_per_job / self.default_memory)

        if number_of_nodes_per_job > 1:
            print('Note: Number of jobs exceed the numbers allowed per queue for jobs with 1 node...\n'
                  'Number of Nodes per job are adjusted to {}'.format(number_of_nodes_per_job))

        start_lines = np.ogrid[0:len(tasks):number_of_parallel_tasks].tolist()
        end_lines = [x + number_of_parallel_tasks for x in start_lines]
        end_lines[-1] = len(tasks)

        if not num_cores_per_task is None:
            self.number_of_parallel_tasks_per_node = self.number_of_cores_per_node // num_cores_per_task
        else:
            self.number_of_parallel_tasks_per_node = math.ceil(number_of_parallel_tasks / number_of_nodes_per_job)


        for start_line, end_line in zip(start_lines, end_lines):
            job_count = start_lines.index(start_line)
            batch_file_name = batch_file + '_{}'.format(job_count)
            job_name = os.path.basename(batch_file_name)

            job_file_lines = self.get_job_file_lines(job_name, batch_file_name, number_of_tasks=end_line-start_line,
                                                     number_of_nodes=number_of_nodes_per_job, work_dir=self.out_dir)

            job_file_name = self.add_tasks_to_job_file_lines(job_file_lines, tasks[start_line:end_line],
                                                             batch_file=batch_file_name,
                                                             number_of_nodes=number_of_nodes_per_job,
                                                             distribute=distribute)

            self.job_files.append(job_file_name)

        return

    def split_multi_node_jobs(self, batch_file, tasks, number_of_nodes, distribute=None, num_cores_per_task=None):
        """
        For multiTask_multiNode: create one job if number_of_nodes <= max_nodes_per_job,
        otherwise split into multiple jobs each with at most max_nodes_per_job nodes.
        """
        max_nodes = self.max_nodes_per_job
        if number_of_nodes <= max_nodes:
            batch_file_name = batch_file + '_0'
            job_name = os.path.basename(batch_file_name)
            job_file_lines = self.get_job_file_lines(job_name, batch_file_name, number_of_tasks=len(tasks),
                                                     number_of_nodes=number_of_nodes, work_dir=self.out_dir)
            self.job_files.append(self.add_tasks_to_job_file_lines(job_file_lines, tasks,
                                                                   batch_file=batch_file_name,
                                                                   number_of_nodes=number_of_nodes,
                                                                   distribute=distribute))
            return

        number_of_jobs = int(np.ceil(number_of_nodes / max_nodes))
        number_of_parallel_tasks = int(np.ceil(len(tasks) / number_of_jobs))
        nodes_needed_per_job = int(np.ceil(number_of_parallel_tasks * float(self.default_num_threads) / (
                self.number_of_cores_per_node * self.number_of_threads_per_core)))
        while nodes_needed_per_job > max_nodes and number_of_jobs < len(tasks):
            number_of_jobs += 1
            number_of_parallel_tasks = int(np.ceil(len(tasks) / number_of_jobs))
            nodes_needed_per_job = int(np.ceil(number_of_parallel_tasks * float(self.default_num_threads) / (
                    self.number_of_cores_per_node * self.number_of_threads_per_core)))
        number_of_nodes_per_job = min(max_nodes, max(nodes_needed_per_job, int(np.ceil(number_of_nodes / number_of_jobs))))

        if not num_cores_per_task is None:
            self.number_of_parallel_tasks_per_node = self.number_of_cores_per_node // num_cores_per_task
        else:
            self.number_of_parallel_tasks_per_node = math.ceil(number_of_parallel_tasks / number_of_nodes_per_job)
            if self.memory_tasks_per_node:
                self.number_of_parallel_tasks_per_node = min(self.number_of_parallel_tasks_per_node, self.memory_tasks_per_node)

        start_lines = np.ogrid[0:len(tasks):number_of_parallel_tasks].tolist()
        end_lines = [x + number_of_parallel_tasks for x in start_lines]
        end_lines[-1] = len(tasks)

        print('Note: number_of_nodes ({}) exceeds MAX_NODES_PER_JOB ({}). Splitting into {} jobs of {} nodes each.'.format(
            number_of_nodes, max_nodes, number_of_jobs, number_of_nodes_per_job))

        for start_line, end_line in zip(start_lines, end_lines):
            job_count = start_lines.index(start_line)
            batch_file_name = batch_file + '_{}'.format(job_count)
            job_name = os.path.basename(batch_file_name)
            job_file_lines = self.get_job_file_lines(job_name, batch_file_name, number_of_tasks=end_line - start_line,
                                                     number_of_nodes=number_of_nodes_per_job, work_dir=self.out_dir)
            job_file_name = self.add_tasks_to_job_file_lines(job_file_lines, tasks[start_line:end_line],
                                                             batch_file=batch_file_name,
                                                             number_of_nodes=number_of_nodes_per_job,
                                                             distribute=distribute)
            self.job_files.append(job_file_name)

    @staticmethod
    def project_dir_of(run_file):
        """Return the project directory of a run file in <project>/run_files (where memory_units.txt is)."""
        return os.path.dirname(os.path.dirname(os.path.abspath(run_file)))

    def get_memory_walltime(self, job_name, job_type='batch'):
        """
        get memory, walltime and number of threads for the job from job_defaults.cfg
        :param job_name: the job file name
        :param job_type: 'batch' or 'script'
        """
        config = putils.get_config_defaults(config_file='job_defaults.cfg')

        if job_type == 'batch':
            step_name = memory_units.job_defaults_row_name(os.path.dirname(job_name), os.path.basename(job_name), config)
        else:
            step_name = job_name

        row = config[step_name] if step_name in config else config['default']
        units_file_dir = self.project_dir_of(job_name)
        use_memory_grid = (job_type == 'batch' and not self.num_memory_units and row['memory_grid'] != 'subset'
                           and os.path.isfile(os.path.join(units_file_dir, memory_units.MEMORY_UNITS_FILE)))

        if use_memory_grid:
            number_of_memory_units = memory_units.units_of_grid(memory_units.read_memory_units(units_file_dir), row['memory_grid'])
        else:
            if self.prefix == 'tops' and job_type == 'batch':
                if self.num_memory_units is None:
                    self.num_memory_units = putils.get_number_of_bursts(self.inps)
            number_of_memory_units = self.num_memory_units or 1

        if self.memory in [None, 'None']:
            if step_name in config:
                c_memory = config[step_name]['c_memory']
                s_memory = config[step_name]['s_memory']
            else:
                c_memory = config['default']['c_memory']
                s_memory = config['default']['s_memory']

            self.default_memory = putils.scale_memory(number_of_memory_units, c_memory, s_memory)
        else:
            c_memory = None
            self.default_memory = self.memory

        # tasks per node the node memory allows (multiTask_multiNode); None: tasks per node from num_threads only
        self.memory_tasks_per_node = None
        if use_memory_grid:
            if c_memory == 'all':
                self.memory_tasks_per_node = 1
            else:
                usable_memory = memory_units.USABLE_MEMORY_FRACTION * float(self.max_memory_per_node)
                self.memory_tasks_per_node = max(1, int(usable_memory // float(self.default_memory)))

        if self.wall_time in [None, 'None']:
            if step_name in config:
                c_walltime = config[step_name]['c_walltime']
                s_walltime = config[step_name]['s_walltime']
                extra_seconds = float(config[step_name]['seconds_factor']) * self.num_data

            else:
                c_walltime = config['default']['c_walltime']
                s_walltime = config['default']['s_walltime']
                extra_seconds = float(config['default']['seconds_factor']) * self.num_data

            if extra_seconds == 0:
                extra_seconds = 1
        else:
            #self.default_wall_time = self.wall_time
            c_walltime = self.wall_time
            s_walltime = '0'
            extra_seconds = 1

        self.default_wall_time = putils.scale_walltime(number_of_memory_units, self.wall_time_factor,
                                                       c_walltime, s_walltime, extra_seconds, self.scheduler)

        if self.scheduler == 'SLURM':
            max_walltime = putils.get_queue_rerun_params(self.platform_name, self.queue_name)['MAX_WALLTIME']
            if putils.walltime_to_seconds(self.default_wall_time) > putils.walltime_to_seconds(max_walltime):
                self.default_wall_time = max_walltime

        if step_name in config:
            self.default_num_threads = config[step_name]['num_threads']
        else:
            self.default_num_threads = config['default']['num_threads']

        #if step_name in config:
        #    self.copy_to_tmp_flag = config[step_name]['copy_to_tmp']
        #else:
        #    self.copy_to_tmp_flag = config['default']['copy_to_tmp']

        return

    def get_job_file_lines(self, job_name, job_file_name, number_of_tasks=1, number_of_nodes=1, work_dir=None):
        """
        Generates the lines of a job submission file that are based on the specified scheduler.
        :param job_name: Name of job.
        :param job_file_name: Name of job file.
        :param number_of_tasks: Number of lines in batch file to be supposed as number of tasks
        :param number_of_nodes: Number of nodes based on number of tasks (each node is able to perform 68 tasks)
        :return: List of lines for job submission file
        """

        # directives based on scheduler
        if self.scheduler == "LSF":
            number_of_tasks = number_of_nodes
            prefix = "\n#BSUB "
            shell = "/bin/bash"
            name_option = "-J {0}"
            project_option = "-P {0}"
            process_option = "-n {0}" + prefix + "-R span[hosts={1}]"
            stdout_option = "-o {0}_%J.o"
            stderr_option = "-e {0}_%J.e"
            queue_option = "-q {0}"
            walltime_limit_option = "-W {0}"
            #memory_option = "-R rusage[mem={0}]"
            memory_option = "-M {}"
            #memory_option = False
            email_option = "-B -u {0}"
        elif self.scheduler == "PBS":
            prefix = "\n#PBS "
            shell = "/bin/bash"
            name_option = "-N {0}"
            project_option = "-A {0}"
            process_option = "-l nodes={0}:ppn={1}"
            stdout_option = "-o {0}_$PBS_JOBID.o"
            stderr_option = "-e {0}_$PBS_JOBID.e"
            queue_option = "-q {0}"
            walltime_limit_option = "-l walltime={0}"
            memory_option = "-l mem={0}"
            email_option = "-m a" + prefix + "-M {0}"
        elif self.scheduler == 'SLURM':

            number_of_tasks = number_of_nodes * self.number_of_cores_per_node

            # if number_of_nodes > 1 and number_of_tasks == 1:
            #     number_of_tasks = number_of_nodes * self.number_of_cores_per_node
            prefix = "\n#SBATCH "
            shell = "/bin/bash"
            name_option = "-J {0}"
            project_option = "-A {0}"
            process_option = "-N {0}" + prefix + "-n {1}"
            stdout_option = "-o {0}_%J.o"
            stderr_option = "-e {0}_%J.e"
            queue_option = "-p {0}"
            email_option = "--mail-user={}" + prefix + "--mail-type=fail"
            walltime_limit_option = "-t {0}"
            memory_option = False
        else:
            raise Exception("ERROR: scheduler {0} not supported".format(self.scheduler))

        if self.queue == 'parallel':
            number_of_nodes *= 16

        job_file_lines = [
            "#! " + shell,
            prefix + name_option.format(os.path.basename(job_name)),
            prefix + project_option.format(os.getenv('JOBSCHEDULER_PROJECTNAME'))
        ]

        if self.email_notif:
            job_file_lines.append(prefix + email_option.format(os.getenv("NOTIFICATIONEMAIL")))

        output_dir = os.path.abspath(work_dir) if work_dir else os.path.abspath(self.out_dir) if hasattr(self, 'out_dir') else os.getcwd()
        job_file_lines.extend([
            prefix + process_option.format(int(number_of_nodes), int(number_of_tasks)),
            prefix + stdout_option.format(os.path.join(output_dir, job_file_name)),
            prefix + stderr_option.format(os.path.join(output_dir, job_file_name)),
            prefix + queue_option.format(self.queue),
            prefix + walltime_limit_option.format(self.default_wall_time),
        ])
        # FA 12/20: memory is not used in launcher under SLURM and jobs submit well under PBS
        #if memory_option:
        #    if not 'launcher' in self.submission_scheme:
        #        job_file_lines.extend([prefix + memory_option.format(self.default_memory)], )
        #    # job_file_lines.extend([prefix + memory_option.format(self.max_memory_per_node)], )

        if self.scheduler == "PBS":
            # export all local environment variables to job
            job_file_lines.append(prefix + "-V")

        if self.queue == 'gpu':
            job_file_lines.append(prefix + "--gres=gpu:4")

        return job_file_lines

    def add_slurm_commands(self, job_file_lines, job_file_name, hostname, batch_file=None, distribute=None):

        #if not self.copy_to_tmp or self.copy_to_tmp_flag == "no":
        if not self.copy_to_tmp:
             return job_file_lines

        job_file_lines.append("\n" )
        job_file_lines.append( "################################################\n" )
        job_file_lines.append( "#   install code on /tmp                       #\n" )
        job_file_lines.append( "################################################\n" )
        # job_file_lines.append( "df -h /tmp\n" )
        # job_file_lines.append( "rm -rf /tmp/rsmas_insar\n" )
        # job_file_lines.append( "mkdir -p /tmp/rsmas_insar\n" )
        # job_file_lines.append( "cp -r $RSMASINSAR_HOME/minsar /tmp/rsmas_insar\n" )
        # job_file_lines.append( "cp -r $RSMASINSAR_HOME/setup  /tmp/rsmas_insar\n" )
        # job_file_lines.append( "mkdir -p /tmp/rsmas_insar/3rdparty ;\n" )

        # if "smallbaseline_wrapper" in job_file_name or "insarmaps" in job_file_name or 'mintpy' in job_file_name:
        #     job_file_lines.append( "mkdir -p /tmp/rsmas_insar/sources\n" )
        #     job_file_lines.append( "cp -r $RSMASINSAR_HOME/sources/MintPy /tmp/rsmas_insar/sources\n" )
        #     job_file_lines.append( "cp -r $RSMASINSAR_HOME/3rdparty/PyAPS /tmp/rsmas_insar/3rdparty\n" )
        #     job_file_lines.append( "cp -r $RSMASINSAR_HOME/sources/insarmaps_scripts /tmp/rsmas_insar/sources\n" )

        # if 'miaplpy' in job_file_name:
        #     job_file_lines.append("mkdir -p /tmp/rsmas_insar/sources\n")
        #     job_file_lines.append("cp -r $RSMASINSAR_HOME/sources/MiNoPy /tmp/rsmas_insar/sources\n")
        #     job_file_lines.append("cp -r $RSMASINSAR_HOME/sources/MintPy /tmp/rsmas_insar/sources\n")


        # job_file_lines.append( "cp -r $RSMASINSAR_HOME/3rdparty/launcher /tmp/rsmas_insar/3rdparty \n" )
        # job_file_lines.append( "cp $SCRATCH/miniconda3.tar /tmp\n" )
        # job_file_lines.append( "tar xf /tmp/miniconda3.tar -C /tmp/rsmas_insar/3rdparty\n" )
        # job_file_lines.append( "rm /tmp/miniconda3.tar\n" )
        # job_file_lines.append( "cp -r $RSMASINSAR_HOME/sources/isce2/contrib/stack/*  /tmp/rsmas_insar/3rdparty/miniconda3/share/isce2\n" )


        # job_file_lines.append( '# remove /scratch and /work from PATH\n' )
        # job_file_lines.append( """export PATH=`echo ${PATH} | awk -v RS=: -v ORS=: '/scratch/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PATH=`echo ${PATH} | awk -v RS=: -v ORS=: '/work/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PATH=`echo ${PATH} | awk -v RS=: -v ORS=: '/home/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PYTHONPATH=`echo ${PYTHONPATH} | awk -v RS=: -v ORS=: '/scratch/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PYTHONPATH=`echo ${PYTHONPATH} | awk -v RS=: -v ORS=: '/home/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PYTHONPATH_RSMAS=`echo ${PYTHONPATH_RSMAS} | awk -v RS=: -v ORS=: '/scratch/ {next} {print}' | sed 's/:*$//'` \n""" )
        # job_file_lines.append( """export PYTHONPATH_RSMAS=`echo ${PYTHONPATH_RSMAS} | awk -v RS=: -v ORS=: '/home/ {next} {print}' | sed 's/:*$//'` \n""" )

        job_file_lines.append("install_code_on_tmp.bash {} --prefix {}\n".format(job_file_name, self.prefix))

        if not distribute is None:
            job_cmd = "copy_data_to_tmp.bash {} {} {}".format(job_file_name, batch_file, self.out_dir)
            if isinstance(distribute, list):
                for item in distribute:
                    job_cmd += ' {}'.format(item)
            else:
                job_cmd += ' {}'.format(distribute)
            job_cmd += '\n'
            job_file_lines.append(job_cmd)
            #job_file_lines.append("copy_data_to_tmp.bash {} {} {} {}\n".format(job_file_name, batch_file, self.out_dir, distribute))
        else:
            job_file_lines.append("copy_data_to_tmp.bash {} {} {}\n".format(job_file_name, batch_file, self.out_dir))

        job_file_lines.append( "# set environment    \n" )
        job_file_lines.append( "export PATH=/bin\n")
        job_file_lines.append( "unset PYTHONPATH\n")
        job_file_lines.append( "export RSMASINSAR_HOME=/tmp/rsmas_insar\n" )

        if self.prefix == 'stripmap':
            job_file_lines.append( "cd $RSMASINSAR_HOME; source ~/accounts/platforms_defaults.bash; source setup/environment.bash; export PATH=$ISCE_STACK/stripmapStack:$PATH; cd -;\n" )
        else:
            job_file_lines.append( "cd $RSMASINSAR_HOME; source ~/accounts/platforms_defaults.bash; source setup/environment.bash; export PATH=$ISCE_STACK/topsStack:$PATH; cd -;\n" )

        # if False:
        #     if not 'unpack_topo_reference' in job_file_name and not 'unpack_secondary_slc' in job_file_name:
        #         job_file_lines.append( "################################################\n" )
        #         job_file_lines.append( "# copy infiles to local /tmp and adjust *.xml  #\n" )
        #         job_file_lines.append( "################################################\n" )

        #         if 'stampede3' in hostname:
        #             job_file_lines.append( 'export CDTOOL=/scratch/01255/siliu/collect_distribute\n' )
        #         elif 'frontera' in hostname:
        #             job_file_lines.append( 'export CDTOOL=/scratch1/01255/siliu/collect_distribute\n' )

        #         job_file_lines.append( 'module load intel/19.1.1 2> /dev/null\n' )
        #         job_file_lines.append( 'export PATH=${PATH}:${CDTOOL}/bin\n' )
        #         job_file_lines.append( '\n' )                                   #keep `\n` for splitting and remove first 12 characters of line

        #     # run_02_unpack_secondary_slc
        #     if "run_02_unpack_secondary_slc" in job_file_name:
        #         job_file_lines.append( "################################################\n" )
        #         job_file_lines.append("module load ooops\n")
        #         job_file_lines.append("dummy-to-pop\n")
        #     #job_file_lines.append("module load python_cacher \n")
        #     #job_file_lines.append("export PYTHON_IO_CACHE_CWD=0\n")
        #     #job_file_lines.append("export PYTHON_IO_TargetDir="/scratch/07187/tg864867/codefalk\n")  #Suggestion from Lei@TACC 3/2021

        #     # run_03_average_baseline
        #     if 'average_baseline' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""
        #         # reference
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference
        #         files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files
        #         # secondarys
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         mkdir -p /tmp/secondarys
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/secondarys/$date /tmp/secondarys
        #             distribute.bash """ + self.out_dir + """/secondarys/$date /tmp/secondarys; mv /tmp/$date /tmp/secondarys
        #         done
        #         files1="/tmp/secondarys/????????/*.xml"
        #         files2="/tmp/secondarys/????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         """)

        #     # run_04_fullBurst_geo2rdr
        #     if 'fullBurst_geo2rdr' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         # reference
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference
        #         files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # geom_reference
        #         #cp -r """ + self.out_dir + """/geom_reference /tmp
        #         distribute.bash """ + self.out_dir + """/geom_reference
        #         files="/tmp/geom_reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # secondarys
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         mkdir -p /tmp/secondarys
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/secondarys/$date /tmp/secondarys
        #             distribute.bash """ + self.out_dir + """/secondarys/$date; mv /tmp/$date /tmp/secondarys
        #         done
        #         files1="/tmp/secondarys/????????/*.xml"
        #         files2="/tmp/secondarys/????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         """)

        #     # run_05_fullBurst_resample
        #     if 'fullBurst_resample' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""
        #         # reference
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference
        #         files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # secondarys
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         mkdir -p /tmp/secondarys
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/secondarys/$date /tmp/secondarys
        #             distribute.bash """ + self.out_dir + """/secondarys/$date; mv /tmp/$date /tmp/secondarys
        #         done
        #         files1="/tmp/secondarys/????????/*.xml"
        #         files2="/tmp/secondarys/????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         """)

        #     # run_07_merge_reference_secondary_slc
        #     if 'merge_reference_secondary_slc' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         # stack
        #         #cp -r """ + self.out_dir + """/stack /tmp
        #         distribute.bash """ + self.out_dir + """/stack
        #         files="/tmp/stack/*xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # reference
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference; files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # coreg_secondarys      (different awk)
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _ '{printf "%s\\n",$NF}' | sed -n '/^[0-9]/p' ) )
        #         ref_date=( $(xmllint --xpath 'string(/productmanager_name/component[@name="instance"]/component[@name="bursts"]/component[@name="burst1"]/property[@name="burststartutc"]/value)' """ \
        #             + self.out_dir + """/reference/IW*.xml | cut -d ' ' -f 1 | sed "s|-||g") )

        #         # remove ref_date from array
        #         index=$(echo ${date_list[@]/$ref_date//} | cut -d/ -f1 | wc -w | tr -d ' ')
        #         unset date_list[$index]
        #         if [[ ${#date_list[@]} -ne 0 ]]; then
        #         mkdir -p /tmp/coreg_secondarys
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/coreg_secondarys/$date /tmp/coreg_secondarys
        #             distribute.bash """ + self.out_dir + """/coreg_secondarys/$date; mv /tmp/$date /tmp/coreg_secondarys
        #         done
        #         files1="/tmp/coreg_secondarys/????????/*.xml"
        #         files2="/tmp/coreg_secondarys/????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         fi
        #         """)

        #     # run_08_generate_burst_igram
        #     if 'generate_burst_igram' in job_file_name and not batch_file is None:
        #         # awk '{printf "%s\\n",$3}' run_03_average_baseline_0 | awk -F _ '{printf "%s\\n",$3}'
        #         # awk '{printf "%s\\n",$3}' run_04_fullBurst_geo2rdr_0 | awk -F _ '{printf "%s\\n",$4}'
        #         # awk '{printf "%s\\n",$3}' run_05_fullBurst_resample_0 | awk -F _ '{printf "%s\\n",$4}'
        #         # awk '{printf "%s\\n",$3}' run_07_merge_reference_secondary_slc_0 | awk -F _ '{printf "%s\\n",$3}'
        #         # awk '{printf "%s\\n",$3}' run_08_generate_burst_igram | awk -F _ '{printf "%s\\n%s\\n",$4,$5}' | sort -n | uniq
        #         # awk '{printf "%s\\n",$3}' run_09_merge_burst_igram_0 | awk -F _merge_igram_ '{printf "%s\\n",$2}' | sort -n | uniq
        #         # awk '{printf "%s\\n",$3}' run_10_filter_coherence | awk -F _igram_filt_coh_ '{printf "%s\\n",$2}' | sort -n | uniq
        #         # awk '{printf "%s\\n",$3}' run_10_filter_coherence | awk -F _ '{printf "%s\\n %s\\n",$5,$6}' | sort -n | uniq
        #         # awk '{printf "%s\\n",$3}' run_11_unwrap | awk -F _igram_unw_ '{printf "%s\\n",$2}' | sort -n | uniq
        #         job_file_lines.append("""

        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _ '{printf "%s\\n%s\\n",$(NF-1),$NF}' | sort -n | uniq ) )
        #         ref_date=( $(xmllint --xpath 'string(/productmanager_name/component[@name="instance"]/component[@name="bursts"]/component[@name="burst1"]/property[@name="burststartutc"]/value)' """ \
        #             + self.out_dir + """/reference/IW*.xml | cut -d ' ' -f 1 | sed "s|-||g") )

        #         # reference
        #         if [[ " ${date_list[@]} " =~ " $ref_date " ]] ; then
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference
        #         files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files
        #         fi

        #         # remove ref_date from array
        #         index=$(echo ${date_list[@]/$ref_date//} | cut -d/ -f1 | wc -w | tr -d ' ')
        #         unset date_list[$index]
        #         if [[ ${#date_list[@]} -ne 0 ]]; then
        #         mkdir -p /tmp/coreg_secondarys
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/coreg_secondarys/$date /tmp/coreg_secondarys
        #             distribute.bash """ + self.out_dir + """/coreg_secondarys/$date; mv /tmp/$date /tmp/coreg_secondarys
        #         done
        #         files1="/tmp/coreg_secondarys/????????/*.xml"
        #         files2="/tmp/coreg_secondarys/????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         fi
        #         """)

        #     # run_09_merge_burst_igram
        #     if 'merge_burst_igram' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         # stack
        #         #cp -r """ + self.out_dir + """/stack /tmp
        #         distribute.bash """ + self.out_dir + """/stack
        #         files="/tmp/stack/*xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # interferograms
        #         pair_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _merge_igram_ '{printf "%s\\n",$2}' | sort -n | uniq) )
        #         mkdir -p /tmp/interferograms
        #         for pair in "${pair_list[@]}"; do
        #         #cp -r """ + self.out_dir + """/interferograms/$pair /tmp/interferograms
        #         distribute.bash """ + self.out_dir + """/interferograms/$pair; mv /tmp/$pair /tmp/interferograms
        #         done
        #         files1="/tmp/interferograms/????????_????????/*.xml"
        #         files2="/tmp/interferograms/????????_????????/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         """)

        #     # run_10_filter_coherence
        #     if 'filter_coherence' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         # merged/interferograms
        #         pair_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _igram_filt_coh_ '{printf "%s\\n",$2}' | sort -n | uniq) )
        #         mkdir -p /tmp/merged/interferograms
        #         for pair in "${pair_list[@]}"; do
        #         #cp -r """ + self.out_dir + """/merged/interferograms/$pair /tmp/merged/interferograms
        #         distribute.bash """ + self.out_dir + """/merged/interferograms/$pair; mv /tmp/$pair /tmp/merged/interferograms
        #         done
        #         files1="/tmp/merged/interferograms/????????_????????/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1

        #         # merged/SLC
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _ '{printf "%s\\n%s\\n",$(NF-1),$NF}' | sort -n | uniq) )
        #         mkdir -p /tmp/merged/SLC
        #         for date in "${date_list[@]}"; do
        #         #cp -r """ + self.out_dir + """/merged/SLC/$date /tmp/merged/SLC
        #         distribute.bash """ + self.out_dir + """/merged/SLC/$date; mv /tmp/$date /tmp/merged/SLC
        #         done
        #         files1="/tmp/merged/SLC/????????/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         """)

        #     # run_11_unwrap
        #     if 'unwrap' in job_file_name and not batch_file is None and not 'miaplpy' in job_file_name:
        #         job_file_lines.append("""

        #         # reference
        #         #cp -r """ + self.out_dir + """/reference /tmp
        #         distribute.bash """ + self.out_dir + """/reference /tmp
        #         files="/tmp/reference/*.xml /tmp/reference/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # merged/interferograms
        #         pair_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _igram_unw_ '{printf "%s\\n",$2}' | sort -n | uniq) )
        #         mkdir -p /tmp/merged/interferograms
        #         for pair in "${pair_list[@]}"; do
        #         #cp -r """ + self.out_dir + """/merged/interferograms/$pair /tmp/merged/interferograms
        #         distribute.bash """ + self.out_dir + """/merged/interferograms/$pair; mv /tmp/$pair /tmp/merged/interferograms
        #         done
        #         files1="/tmp/merged/interferograms/????????_????????/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         """)

        #     #####################################################
        #     ##############  stripmap ############################
        #     #####################################################

        #     # run_01_crop
        #     if 'crop' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         mkdir -p /tmp/SLC
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/SLC/$date /tmp/SLC
        #             distribute.bash """ + self.out_dir + """/SLC/$date; mv /tmp/$date /tmp/SLC
        #         done
        #         files1="/tmp/SLC/????????/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         """)
        #     # run_02_reference:  no copy-to-tmp: only one file
        #     # run_03_focus_split: no copy-to-tmp because writes into output directory

        #     # run_04_geo2rdr_coarseResamp
        #     if 'geo2rdr_coarseResamp' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         # cropped reference and secondarys
        #         ref_date=( $(awk '{printf "%s\\n",$3}' """ + self.out_dir +  """/run_files/run_02_reference | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         mkdir -p /tmp/SLC_crop
        #         #cp -r """ + self.out_dir + """/SLC_crop/$ref_date /tmp/SLC_crop
        #         distribute.bash """ + self.out_dir + """/SLC_crop/$ref_date; mv /tmp/$ref_date /tmp/SLC_crop
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/SLC_crop/$date /tmp/SLC_crop
        #             distribute.bash """ + self.out_dir + """/SLC_crop/$date; mv /tmp/$date /tmp/SLC_crop
        #         done

        #         files="/tmp/SLC_crop/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files

        #         # geom_reference
        #         mkdir -p /tmp/merged
        #         #cp -r """ + self.out_dir + """/merged/geom_reference /tmp/merged
        #         distribute.bash """ + self.out_dir + """/merged/geom_reference; mv /tmp/geom_reference /tmp/merged
        #         """)

        #     # run_05_refineSecondaryTiming
        #     if 'refineSecondaryTimin' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         mkdir -p /tmp/SLC_crop
        #         mkdir -p /tmp/coregSLC/Coarse

        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' |  sort -n | uniq ) )
        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/SLC_crop/$date /tmp/SLC_crop
        #             #cp -r """ + self.out_dir + """/coregSLC/Coarse/$date /tmp/coregSLC/Coarse
        #             distribute.bash """ + self.out_dir + """/SLC_crop/$date; mv /tmp/$date /tmp/SLC_crop
        #             distribute.bash """ + self.out_dir + """/coregSLC/Coarse/$date; mv /tmp/$date /tmp/coregSLC/Coarse
        #         done

        #         files1="/tmp/SLC_crop/*/*.xml"
        #         files2="/tmp/coregSLC/Coarse/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         """)

        #     # run_06_invertMisreg : only one process. Coule be copied over if needed

        #     # run_07_fineResamp
        #     if 'fineResamp' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         mkdir -p /tmp/SLC_crop
        #         mkdir -p /tmp/coregSLC/Coarse
        #         mkdir -p /tmp/offsets

        #         ref_date=( $(awk '{printf "%s\\n",$3}' """ + self.out_dir +  """/run_files/run_02_reference | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | grep config_fineResamp | awk -F _ '{printf "%s\\n",$NF}' ) )

        #         #cp -r """ + self.out_dir + """/SLC_crop/$ref_date /tmp/SLC_crop
        #         distribute.bash """ + self.out_dir + """/SLC_crop/$ref_date; mv /tmp/$ref_date /tmp/SLC_crop

        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/SLC_crop/$date /tmp/SLC_crop
        #             #cp -r """ + self.out_dir + """/coregSLC/Coarse/$date /tmp/coregSLC/Coarse
        #             #cp -r """ + self.out_dir + """/offsets/$date /tmp/offsets
        #             distribute.bash """ + self.out_dir + """/SLC_crop/$date; mv /tmp/$date /tmp/SLC_crop
        #             distribute.bash """ + self.out_dir + """/coregSLC/Coarse/$date; mv /tmp/$date /tmp/coregSLC/Coarse
        #             distribute.bash """ + self.out_dir + """/offsets/$date; mv /tmp/$date /tmp/offsets
        #         done

        #         files1="/tmp/SLC_crop/*/*.xml"
        #         files2="/tmp/coregSLC/Coarse/*/*.xml"
        #         files3="/tmp/offsets/*/*.xml"
        #         old=""" + self.out_dir + """
        #         sed -i "s|$old|/tmp|g" $files1
        #         sed -i "s|$old|/tmp|g" $files2
        #         sed -i "s|$old|/tmp|g" $files3

        #         """)

        #     # run_08_grid_baseline
        #     if 'grid_baseline' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         mkdir -p /tmp/merged/SLC

        #         ref_date=( $(awk '{printf "%s\\n",$3}' """ + self.out_dir +  """/run_files/run_02_reference | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file +  """ | awk -F _ '{printf "%s\\n",$NF}' ) )

        #         #cp -r """ + self.out_dir + """/merged/SLC/$ref_date/ /tmp/merged/SLC
        #         #distribute.bash """ + self.out_dir + """/merged/SLC/$ref_date/; mv /tmp/$ref_date /tmp/merged/SLC

        #         date_list+=($ref_date)
        #         #date_list=( $(echo "${date_list[@]}" | sort -n | uniq) )
        #         date_list=( $(printf "%s\\n" ${date_list[@]} | sort -n | uniq) )

        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/merged/SLC/$date/ /tmp/merged/SLC
        #             distribute.bash """ + self.out_dir + """/merged/SLC/$date/; mv /tmp/$date /tmp/merged/SLC
        #         done

        #         """)

        #     # run_09_igram
        #     if 'run_09_igram' in job_file_name and not batch_file is None:
        #         job_file_lines.append("""

        #         mkdir -p /tmp/merged/SLC
        #         mkdir -p /tmp/SLC_crop

        #         ref_date=( $(awk '{printf "%s\\n",$3}' """ + self.out_dir +  """/run_files/run_02_reference | awk -F _ '{printf "%s\\n",$NF}' ) )
        #         date_list=( $(awk '{printf "%s\\n",$3}' """ + batch_file + """ | awk -F _ '{printf "%s\\n%s\\n",$(NF-1),$NF}' ) )

        #         #cp -r """ + self.out_dir + """/merged/SLC/$ref_date/ /tmp/merged/SLC
        #         #distribute.bash """ + self.out_dir + """/merged/SLC/$ref_date/; mv /tmp/$ref_date /tmp/merged/SLC

        #         date_list+=($ref_date)
        #         date_list=( $(printf "%s\\n" ${date_list[@]} | sort -n | uniq) )


        #         for date in "${date_list[@]}"; do
        #             #cp -r """ + self.out_dir + """/merged/SLC/$date/ /tmp/merged/SLC
        #             distribute.bash """ + self.out_dir + """/merged/SLC/$date/; mv /tmp/$date /tmp/merged/SLC
        #             distribute.bash """ + self.out_dir + """/SLC_crop/$date/; mv /tmp/$date /tmp/SLC_crop
        #         done

        #         """)

        # for MiNoPy jobs
        #if not distribute is None:
        #    # DO NOT LOAD 'intel/19.1.1' HERE
        #    job_file_lines.append("""
        #    ###### for MiNoPy ########################################
        #    distribute.bash """ + distribute + """
        #    """)
        #    #job_file_lines.append("# for MiNoPy\n")
        #    #job_file_lines.append("{} {}\n".format('distribute.bash', distribute))


        # tmp1 = job_file_lines.pop()
        # tmp2 = tmp1.split('\n')
        # tmp3 = []
        # for item in tmp2:
        #     job_file_lines.append( item[12:] + '\n')

        # check space after copy-to-tmp
        #job_file_lines.append( """echo After copy-to-tmp: `df -h /tmp`\n""" )
        #job_file_lines.append( """module purge\n""" )

        return job_file_lines

    def add_tasks_to_job_file_lines(self, job_file_lines, tasks, batch_file=None, number_of_nodes=1, distribute=None):
        """
        complete job file lines based on job submission scheme. if it uses launcher, add launcher specific lines
        :param job_file_lines: raw job file lines from function 'get_job_file_lines'
        :param tasks:number of tasks to be include in this job
        :param batch_file: name of batch file containing tasks
        :return:
        """
        do_launcher = False
        if self.scheduler == 'SLURM':
            hostname = subprocess.Popen("hostname", shell=True, stdout=subprocess.PIPE).stdout.read().decode("utf-8")
            if not hostname.startswith('login') or not hostname.startswith('comet'):
                do_launcher = True

        job_file_name = "{0}.job".format(batch_file)

        tasks_with_output = []
        if 'launcher' in self.submission_scheme or do_launcher:
            # Remove trailing empty lines and then the last task if it is 'wait'
            while tasks and not tasks[-1].strip():
                tasks.pop()
            if tasks and tasks[-1].strip().startswith('wait'):
                tasks = tasks[:-1]

            for line in tasks:
                config_file = putils.extract_config_file_from_task_string(line)
                date_string = putils.extract_date_string_from_config_file_name(config_file)

                if 'burst2safe' in job_file_name:
                    date_string = putils.extract_date_string_from_burst2safe_command(line)
                    
                prepend_str=''
                if os.getenv('PROFILE_FLAG', '0') in ['1', 'True']:
                    prepend_str = f"/usr/bin/time -v -o {os.path.abspath(batch_file)}_{date_string}_$LAUNCHER_JID.time_log "
                # a read failure on the zip makes ISCE skip the swath silently
                if 'unpack_topo_reference' in job_file_name or 'unpack_secondary_slc' in job_file_name:
                    prepend_str += 'retry_on_output_string.bash "Input/output error" 3 '
                tasks_with_output.append("{}{} > {} 2>{}\n".format(prepend_str, line.split('\n')[0],
                                                                 os.path.abspath(batch_file) + '_' + date_string + '_$LAUNCHER_JID.o',
                                                                 os.path.abspath(batch_file) + '_' + date_string + '_$LAUNCHER_JID.e'))
                #tasks_with_output.append("{} > {} 2>{}\n".format(line.split('\n')[0],
                #                                                 os.path.abspath(batch_file) + '_' + date_string + '_$LAUNCHER_JID.o',
                #                                                 os.path.abspath(batch_file) + '_' + date_string + '_$LAUNCHER_JID.e'))
            if os.path.exists(batch_file):
                os.remove(batch_file)

            with open(batch_file, 'w+') as batch_f:
                    batch_f.writelines(tasks_with_output)

            if self.scheduler == 'SLURM':
               job_file_lines = self.add_slurm_commands(job_file_lines, job_file_name, hostname,
                                                        batch_file=batch_file, distribute=distribute)

            #if self.queue in ['gpu', 'rtx', 'rtx-dev']:
            #    job_file_lines.append("\n\nmodule load launcher_gpu")
            #else:
            #    job_file_lines.append("\n\nmodule load launcher")

            #job_file_lines.append("\n\n#falk module load launcher")

            job_file_lines.append( "\n################################################\n" )
            job_file_lines.append( "# execute tasks with launcher\n" )
            job_file_lines.append( "################################################\n" )
            job_file_lines.append( "export OMP_NUM_THREADS={0}\n".format(self.default_num_threads))
            job_file_lines.extend(create_cslc_pixi_gdal_proj_exports(batch_file))
            job_file_lines.append( "export LAUNCHER_PPN={0}\n".format(self.number_of_parallel_tasks_per_node))
            job_file_lines.append( "export LAUNCHER_NHOSTS={0}\n".format(number_of_nodes))
            job_file_lines.append( "export LAUNCHER_JOB_FILE={0}\n".format(batch_file))
            run_dir = os.path.dirname(os.path.abspath(batch_file))
            # ALOS-2 task wrappers live under run_files/tasks. Launcher must start in
            # the project directory; /dev/shm cannot see those scripts.
            if any("alosStack/" in line or "run_files/tasks/" in line for line in tasks):
                launcher_workdir = os.path.dirname(run_dir) if os.path.basename(run_dir) == "run_files" else run_dir
                job_file_lines.append(f"export LAUNCHER_WORKDIR={launcher_workdir}\n")
            else:
                job_file_lines.append("""export LAUNCHER_WORKDIR=/dev/shm\n""")
                job_file_lines.append("""cd /dev/shm\n""")
            #job_file_lines.append( "export PATH={0}:$PATH\n".format(self.stack_path))

            if self.remora:
                job_file_lines.append("\nmodule load  gcc/13.2.0  mvapich-plus-cpu/4.0b")
                job_file_lines.append("\nmodule load  gcc/13.2.0  mvapich-plus-pvc/4.0b")
                job_file_lines.append("\nmodule load  intel/24.0  impi/21.11")
                job_file_lines.append("\nmodule load  intel/24.0  mvapich/3.0")
                job_file_lines.append("\nmodule load  opencilk/2.1.0  mvapich-plus-cpu/4.0b")
                job_file_lines.append("\nmodule load  opencilk/2.1.0  mvapich-plus-pvc/4.0b")

                job_file_lines.append("\n\nmodule load remora")
                job_file_lines.append("\nremora $LAUNCHER_DIR/paramrun\n")
                job_file_lines.append("\nmv remora_$SLURM_JOB_ID " + os.path.dirname(batch_file) + '/remora_' +os.path.basename(batch_file) + "\n")

            else:
                job_file_lines.append("$LAUNCHER_DIR/paramrun\n")

            with open(os.path.join(self.out_dir, job_file_name), "w+") as job_f:
                job_f.writelines(job_file_lines)


        else:

            for count, line in enumerate(tasks):
                tasks_with_output.append("{} > {} 2>{} &\n".format(line.split('\n')[0],
                                                                 os.path.abspath(batch_file) + '_{}.o'.format(count),
                                                                 os.path.abspath(batch_file) + '_{}.e'.format(count)))

            if self.scheduler == 'SLURM':

               job_file_lines.append("\nexport LD_PRELOAD=/home1/apps/tacc-patches/python_cacher/myopen.so")

            job_file_lines.append("\n\nexport OMP_NUM_THREADS={0}\n".format(self.default_num_threads))
            job_file_lines.extend(create_cslc_pixi_gdal_proj_exports(batch_file))
            job_file_lines.append("export PATH={0}:$PATH\n".format(self.stack_path))

            job_file_lines.append("\n")

            for line in tasks_with_output:
                job_file_lines.append(line)

            job_file_lines.append("\nwait")

            with open(os.path.join(self.out_dir, job_file_name), "w+") as job_f:
                job_f.writelines(job_file_lines)

        return job_file_name


def sweets_pixi_prefix():
    """Return SWEETS pixi env prefix ($SWEETS_ENV or $MINSAR_HOME/tools/sweets/.pixi)."""
    sweets_env = os.environ.get("SWEETS_ENV")
    if sweets_env:
        return sweets_env
    minsar_home = os.environ.get("MINSAR_HOME")
    if minsar_home:
        return os.path.join(minsar_home, "tools", "sweets", ".pixi", "envs", "default")
    return None


def create_cslc_pixi_gdal_proj_exports(batch_file):
    """PROJ/GDAL exports so COMPASS uses SWEETS pixi, not inherited minsar conda."""
    if "create_cslc" not in os.path.basename(str(batch_file or "")):
        return []
    prefix = sweets_pixi_prefix()
    if not prefix:
        raise RuntimeError("create_cslc job needs SWEETS_ENV or MINSAR_HOME for pixi PROJ/GDAL")
    proj = os.path.join(prefix, "share", "proj")
    gdal = os.path.join(prefix, "share", "gdal")
    if not os.path.isdir(proj):
        raise RuntimeError("SWEETS pixi PROJ directory not found: {}".format(proj))
    return [
        "export PROJ_LIB={0}\n".format(proj),
        "export PROJ_DATA={0}\n".format(proj),
        "export GDAL_DATA={0}\n".format(gdal),
    ]


def check_words_in_file(errfile, eword):
    """
    Checks for existence of a specific word in a file
    :param errfile: The file to be checked
    :param eword: The word to search for in the file
    :return: True if the word is in the file
    """

    with open(errfile, 'r') as f:
        lines = f.readlines()

    check_eword = [eword in item for item in lines]

    if np.sum(1*check_eword) > 0:
        return True
    else:
        return False


def set_job_queue_values(args):

    template = auto_template_not_existing_options(args)
    submission_scheme = template['job_submission_scheme']
    if submission_scheme == 'auto' or os.getenv('JOB_SUBMISSION_SCHEME') == SINGLE_NODE_SCHEME:   # --single-node wins over the template
        if os.getenv('JOB_SUBMISSION_SCHEME'):
            submission_scheme = os.getenv('JOB_SUBMISSION_SCHEME')
        else:
            submission_scheme = 'launcher_multiTask_singleNode'
    # the job files of a one-node run are sized for the node the run is on, not for the queue that was asked for
    node = node_resources() if submission_scheme == SINGLE_NODE_SCHEME else None
    on_node = bool(node) and node['where'] == 'compute_node'
    if on_node and node['queue']:
        if args.queue and args.queue != node['queue']:
            print(f"--queue {args.queue} ignored on a node of queue {node['queue']}")
        args.queue = node['queue']
    hostname = subprocess.Popen("hostname -f", shell=True, stdout=subprocess.PIPE).stdout.read().decode("utf-8")

    # for platform in supported_platforms:  # FA 8/24 : no need as we only work on known platforms
    #     if platform in hostname:
    #         platform_name = platform
    #         break
    #     else:
    #         platform_name = None
    platform_name = os.getenv('PLATFORM_NAME')
    scheduler = os.getenv('JOBSCHEDULER')

    if args.queue:
        template['QUEUENAME'] = args.queue
    elif os.getenv('QUEUENAME'):
        template['QUEUENAME'] = os.getenv('QUEUENAME')

    #template['WALLTIME_FACTOR'] = os.getenv('WALLTIME_FACTOR')

    check_auto = {'queue_name': template['QUEUENAME'],
                  'number_of_cores_per_node': template['CPUS_PER_NODE'],
                  'number_of_threads_per_core': template['THREADS_PER_CORE'],
                  'max_jobs_pu': template['MAX_JOBS_PU'],
                  'max_submit': template['MAX_SUBMIT'],
                  'wall_time_factor': template['WALLTIME_FACTOR'],
                  'max_memory_per_node': template['MEM_PER_NODE'],
                  'max_nodes_per_job': template.get('MAX_NODES_PJ', template.get('MAX_NODES_PER_JOB', 'auto'))}

    for key in check_auto.keys():
        if not check_auto[key] == 'auto':
            if key == 'wall_time_factor':
                check_auto[key] = float(check_auto[key])
            elif not key == 'queue_name':
                check_auto[key] = int(check_auto[key])

    if platform_name in supported_platforms:
        with open(queue_config_file, 'r') as f:
            lines = f.readlines()
        for line in lines:
            if line.startswith('PLATFORM_NAME'):
                queue_header = lines[0].split()
                break
        for line in lines:
            if not line.startswith('#') and line.startswith(platform_name):
                split_values = line.split()
                default_queue = split_values[queue_header.index('QUEUENAME')]
                if check_auto['queue_name'] in ['auto', 'NONE', 'None']:
                    check_auto['queue_name'] = default_queue
                if default_queue == check_auto['queue_name']:
                    if check_auto['number_of_cores_per_node'] == 'auto':
                        check_auto['number_of_cores_per_node'] = int(split_values[queue_header.index('CPUS_PER_NODE')])
                    if check_auto['number_of_threads_per_core'] == 'auto':
                        check_auto['number_of_threads_per_core'] = int(split_values[queue_header.index('THREADS_PER_CORE')])
                    if check_auto['max_submit'] == 'auto':
                        check_auto['max_submit'] = int(split_values[queue_header.index('MAX_SUBMIT')])
                    if check_auto['max_jobs_pu'] == 'auto':
                        check_auto['max_jobs_pu'] = int(split_values[queue_header.index('MAX_JOBS_PU')])
                    if check_auto['max_memory_per_node'] == 'auto':
                        check_auto['max_memory_per_node'] = int(split_values[queue_header.index('MEM_PER_NODE')])
                    if check_auto['wall_time_factor'] == 'auto':
                        check_auto['wall_time_factor'] = float(split_values[queue_header.index('WALLTIME_FACTOR')])
                    if check_auto['max_nodes_per_job'] == 'auto':
                        col = 'MAX_NODES_PJ' if 'MAX_NODES_PJ' in queue_header else 'MAX_NODES_PER_JOB'
                        check_auto['max_nodes_per_job'] = int(split_values[queue_header.index(col)])

                    break
                #else:
                #    if default_queue == 'None':
                #        continue
                #    else:
                #        break

    # scheduler = 'SLURM'
    # platform_name = 'stampede3'


    if on_node:
        check_auto['number_of_cores_per_node'] = int(node['cores'])
        check_auto['max_memory_per_node'] = int(node['memory_mb'])

    def_auto = [None, 16, 1, 1, 16000, 1, 999, 999]
    i = 0
    for key, value in check_auto.items():
        if check_auto[key] == 'auto':
            check_auto[key] = def_auto[i]
            i += 1

    out_puts = (submission_scheme, platform_name, scheduler, check_auto['queue_name'], check_auto['number_of_cores_per_node'],
                check_auto['number_of_threads_per_core'], check_auto['max_jobs_pu'],
                check_auto['max_memory_per_node'], check_auto['wall_time_factor'], check_auto['max_submit'],
                check_auto['max_nodes_per_job'])

    return out_puts


def auto_template_not_existing_options(args):

    job_options = ['QUEUENAME', 'CPUS_PER_NODE', 'THREADS_PER_CORE', 'MAX_JOBS_PU', 'MAX_SUBMIT',
                   'WALLTIME_FACTOR', 'MEM_PER_NODE', 'MAX_NODES_PJ', 'job_submission_scheme']

    if hasattr(args, 'custom_template_file') and args.custom_template_file:
        from minsar.objects.dataset_template import Template
        template = Template(args.custom_template_file).options

        for option in job_options:
            if not option in template:
                template[option] = 'auto'
    else:
        template = {}
        for option in job_options:
            template[option] = 'auto'

    return template

###################################################################################################


if __name__ == "__main__":
    PARAMS = parse_arguments(sys.argv[1::])

    job_obj = JOB_SUBMIT(PARAMS)
    job_obj.write_batch_jobs(distribute=PARAMS.distribute)
    if PARAMS.writeonly is False:
        status = job_obj.submit_batch_jobs()
