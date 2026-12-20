echo "sourcing ${BASH_SOURCE[0]#$MINSAR_HOME/} ..."

# Ensure MINSAR_HOME is set and environment is sourced
if [[ -z "$MINSAR_HOME" || ! -d "$MINSAR_HOME" ]]; then
    # Determine MINSAR_HOME from utils.sh location (go up 3 levels: lib -> minsar -> root)
    _utils_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    export MINSAR_HOME="$(dirname "$(dirname "$_utils_dir")")"
    cd $MINSAR_HOME
    unset PYTHONPATH
    source setup/platforms_defaults.bash
    source setup/environment.bash
    export PATH=$ISCE_STACK/topsStack:$PATH
    cd - > /dev/null || true
fi

#############################################################################
# Function: run_command: executes a command and generates stdout and stderr files
# Usage: run_command <command>
# Example: run_command "smallbaselineApp.py $SAMPLESDIR/unittestGalapagosSenD128.template --dir mintpy"
# Example: run_command "smallbaselineApp.py $SAMPLESDIR/unittestGalapagosSenD128.template --dir mintpy --slurm"
function qrun_command() {
    function show_help() {
        echo "Usage: run_command [OPTIONS] COMMAND"
        echo
        echo "Options:"
        echo "  -h, --help           Show this help message and exit."
        echo "      --prefix PREFIX  Specify a prefix for output files (default: 'out')."
        echo "      --verbose        Enable verbose mode (output is displayed on the terminal)."
        echo "      --slurm          Generate and execute a SLURM jobfile."
        echo
        echo "COMMAND:"
        echo "  The command to execute. All arguments after the options will be treated as the command."
        echo
        echo "Examples:"
        echo "  run_command ls -l"
        echo "  run_command \"ls -l\""
        echo "  run_command --verbose --prefix out1 \"ls -l\""
        echo
        echo "Description:"
        echo "  This function executes a specified command and captures output and errors."
        echo "  In verbose mode, command output is also isplayed on the terminal."
    }
    # Initialize variables
    local verbose=0        # Flag to determine if verbose mode is enabled
    local out_prefix="out0" # Default prefix for output files
    local slurm=0        # Flag to determine if verbose mode is enabled
    local cmd=""           # Variable to store the command to execute

    # Parse options using getopt for long options and reorder the command-line arguments
    TEMP=$(getopt -o h --long help,prefix:,slurm,verbose -- "$@")
    if [ $? -ne 0 ]; then
        echo "Error: Failed to parse options." >&2
        return 1
    fi
    eval set -- "$TEMP"

    # Process parsed options
    while true; do
        case "$1" in
            --prefix)
                out_prefix="$2"
                shift 2
                ;;
            --verbose)
                verbose=1
                shift
                ;;
            --dir)
                processing_dir="$2"
                shift 2
                ;;
            --slurm)
                slurm=1
                shift
                ;;
            -h|--help)
                show_help
                return 0
                ;;
            --)
                shift
                break
                ;;
            *)
                # This should never happen
                echo "Error: Unexpected option '$1'." >&2
                return 1
                ;;
        esac
    done

    # Check if the command is provided
    if [ $# -lt 1 ]; then
        echo "Error: Missing command to execute." >&2
        echo "Use --help for usage information." >&2
        return 1
    fi

    # Combine all remaining arguments into the command string
    cmd="$*"

    # Extract the first token of the command for naming output files
    local base_cmd
    base_cmd="$(echo "$cmd" | awk '{print $1}')"
    base_cmd="$(basename "$base_cmd")"
    base_cmd="${base_cmd%.bash}"
    base_cmd="${base_cmd%.sh}"
    base_cmd="${base_cmd%.py}"
    base_cmd="$(echo "$base_cmd" | sed 's/[^A-Za-z0-9._-]/_/g')"

    log_command_line "$cmd"
    ## Generate a timestamp for logging
    #local timestamp
    #timestamp="$(date +"%Y%m%d:%H-%M")"

    ## Log the command being run
    #echo "Running.... $cmd"
    #echo "${timestamp} * $cmd" | tee -a log

    # Define output and error file names with the specified prefix
    local out_file="${out_prefix}_${base_cmd}.o"
    local err_file="${out_prefix}_${base_cmd}.e"

    if [ "$slurm" -eq 1 ]; then
        create_slurm_jobfile.sh "$cmd"

        app_cmd_str="$cmd"
        read -r -a cmd_array <<< "$app_cmd_str"
        app_cmd="${cmd_array[0]}"
        base_cmd="$(basename "$app_cmd")"
        base_cmd="${base_cmd%.py}"
        base_cmd="${base_cmd%.sh}"
        base_cmd="${base_cmd%.bash}"
        job_file="${base_cmd}.job"

        echo "Running....   sbatch $job_file"
        sleep 100
        local exit_status="${PIPESTATUS[0]}"
    elif [ "$verbose" -eq 1 ]; then
        # In verbose mode, pipe stdout to both the out_file and the terminal, stderr is still redirected to the err_file
        eval "$cmd" 2>"$err_file" | tee "$out_file"
        # Capture the exit status of the command (not tee)
        local exit_status="${PIPESTATUS[0]}"
    else
        # In non-verbose mode, redirect stdout tbasho out_file and stderr to err_file
        eval "$cmd" >"$out_file" 2>"$err_file"
        local exit_status="$?"
    fi

    # Check the exit status of the command
    if [[ $exit_status -ne 0 ]]; then
        echo "Error: Command '$cmd' exited with a non-zero status ($exit_status)." >&2
        exit 1
    fi
}

###############################################################################
# Function: log_command_line: logs command in log file
# Usage: log_command_line <command>
function log_command_line() {
    #set -x
    local log_file="$1"
    shift  # shift off the log file path, leaving only the command args

    local timestamp
    #timestamp="$(date '+%Y%m%d:%H-%M')"
    #timestamp="$(date '+%Y%m%d:%H-%M')"
    timestamp="$(date +"%Y%m%d:%H-%M")"
    #echo QQ "$(date +"%Y%m%d:%H-%M")
    #echo QQQ $timestamp
    # echo "$(date +"%Y%m%d:%H-%M") * minsarApp.bash $template_print_name ${@:2}" | tee -a "${WORK_DIR}"/log



    local transformed_args=()
    for arg in "$@"; do

        # Only transform if the arg ends in ".template".
        if [[ "$arg" == *.template ]]; then
            local arg_dir  arg_basename
            arg_dir="$(dirname "$arg")"
            arg_basename="$(basename "$arg")"

            # Replace directory with $TE or $SAMPLESDIR
            if [[ "$arg_dir" == "$TEMPLATES" ]]; then
                transformed_args+=( "\$TE/$arg_basename" )
            elif [[ "$arg_dir" == "$SAMPLESDIR" ]]; then
                transformed_args+=( "\$SAMPLESDIR/$arg_basename" )
            else
                transformed_args+=( "$arg" )
            fi
        else
            transformed_args+=( "$arg" )
        fi
    done

    echo "${timestamp} * ${0##*/} ${transformed_args[*]}" | tee -a "$log_file"
}

###############################################################################
# Function: get_queue_parameter: gets parameters from defaults/queue.cfg
# Usage: get_queue_parameter <command>
# Example: get_queue_parameter --help
# Example: get_queue_parameter CPUS_PER_NODE
function get_queue_parameter() {

    # Local function to show usage
    function _show_help_get_queue_parameter() {
        cat << EOF
Usage: get_queue_parameter [--help] [--platform-name <PLATFORM>] [--queuename <QUEUE>] <param_name>

Options:
  --help                    Show usage information and exit
  --platform-name           Platform name (default: \$PLATFORM_NAME)
  --queuename               Queue name (default: \$QUEUENAME)

Positional Argument:
  <param_name>              e.g. CPUS_PER_NODE, THREADS_PER_CORE, etc.

Description:
  Looks up <param_name> in minsar/defaults/queues.cfg and prints to stdout

Examples:
  get_queue_parameter --platform-name stampede3 --queuename skx CPUS_PER_NODE
  get_queue_parameter CPUS_PER_NODE

EOF
    }

    # Default platform_name / queue_name from environment
    local _platform_name="${PLATFORM_NAME:-}"
    local _queuename="${QUEUENAME:-}"

    local TEMP
    TEMP="$(getopt \
        -o '' \
        --long help,platform-name:,queuename: \
        -n 'get_queue_parameter' -- "$@")"

    if [[ $? -ne 0 ]]; then
        echo "Error: Invalid options to get_queue_parameter." >&2
        return 1
    fi

    eval set -- "$TEMP"

    while true; do
        case "$1" in
            --help)
                _show_help_get_queue_parameter
                return 0
                ;;
            --platform-name)
                _platform_name="$2"
                shift 2
                ;;
            --queuename)
                _queuename="$2"
                shift 2
                ;;
            --)
                shift
                break
                ;;
            *)
                echo "Error: Unexpected option '$1'." >&2
                return 1
                ;;
        esac
    done

    # We expect exactly 1 leftover: <param_name>
    if [[ $# -ne 1 ]]; then
        echo "Error: Must supply exactly 1 <param_name> argument." >&2
        _show_help_get_queue_parameter
        return 1
    fi
    local param_name="$1"

    # Ensure we have platform_name / queue_name
    if [[ -z "$_platform_name" ]]; then
        echo "Error: No platform name provided, and \$PLATFORM_NAME is empty." >&2
        return 1
    fi
    if [[ -z "$_queuename" ]]; then
        echo "Error: No queue name provided, and \$QUEUENAME is empty." >&2
        return 1
    fi

    # Read from MINSAR_HOME/minsar/defaults/queues.cfg
    local cfg_file="$MINSAR_HOME/minsar/defaults/queues.cfg"
    if [[ ! -f "$cfg_file" ]]; then
        echo "Error: queues.cfg not found at $cfg_file" >&2
        return 1
    fi

    # Read the header line
    local header
    header="$(head -1 "$cfg_file")"

    local -a header_array
    read -ra header_array <<< "$header"

    # Find the column index of param_name
    local param_index=-1
    for i in "${!header_array[@]}"; do
        if [[ "${header_array[$i]}" == "$param_name" ]]; then
            param_index=$i
            break
        fi
    done

    if [[ $param_index -lt 0 ]]; then
        echo "Error: Parameter '$param_name' not found in header of $cfg_file." >&2
        return 1
    fi

    # Find the line matching <_platform_name> <_queuename>
    local line
    line="$(
      awk -v plat="$_platform_name" -v que="$_queuename" '
        NR>1 && $1==plat && $2==que {print $0}
      ' "$cfg_file"
    )"

    if [[ -z "$line" ]]; then
        echo "Error: No matching line found for '$_platform_name' '$_queuename' in $cfg_file." >&2
        return 1
    fi

    # Extract the value from the found line
    local value
    value="$(echo "$line" | awk -v col=$((param_index+1)) '{print $col}')"

    # Print the result
    echo "$value"
}

###############################################################################
# Function: get_slurm_job_parameter: gets parameters from defaults/job_defaults.cfg
# Usage: get_slurm_job_parameter <command>
# Example: get_slurm_job_parameter --jobname create_runfiles c_walltime
# Example: get_slurm_job_parameter --help
function get_slurm_job_parameter() {

    # Local function to show usage
    function show_help() {
        cat << EOF
Usage: get_slurm_job_parameter [--help] [--jobname <JOBNAME>] <param_name>

Options:
  --help                Show usage information and exit
  --jobname <JOBNAME>   Name of the job (required)

Positional Argument:
  <param_name>          e.g. c_walltime, s_walltime, c_memory, s_memory, etc.

Description:
  Reads \$MINSAR_HOME/minsar/defaults/job_defaults.cfg, which contains lines of
  the form:
    jobname c_walltime s_walltime seconds_factor c_memory s_memory ...
  Looks for a row whose first column is <JOBNAME>, then extracts the column
  named <param_name>.

Examples:
  get_slurm_job_parameter --jobname create_runfiles c_walltime
  get_slurm_job_parameter --jobname create_runfiles c_memory
EOF
    }

    local _jobname=""

    local TEMP
    TEMP="$(getopt \
        -o '' \
        --long help,jobname: \
        -n 'get_slurm_job_parameter' -- "$@")"

    if [[ $? -ne 0 ]]; then
        echo "Error: Invalid options to get_slurm_job_parameter." >&2
        return 1
    fi

    eval set -- "$TEMP"

    while true; do
        case "$1" in
            --help)
                show_help
                return 0
                ;;
            --jobname)
                _jobname="$2"
                shift 2
                ;;
            --)
                shift
                break
                ;;
            *)
                echo "Error: Unexpected option '$1'." >&2
                return 1
                ;;
        esac
    done

    # After parsing, we expect exactly 1 leftover: <param_name>
    if [[ $# -ne 1 ]]; then
        echo "Error: Must supply exactly 1 <param_name> argument." >&2
        show_help
        return 1
    fi
    local param_name="$1"

    ###########################################################################
    # Ensure we have a jobname
    ###########################################################################
    if [[ -z "$_jobname" ]]; then
        echo "Error: No jobname provided. Use --jobname <JOBNAME>." >&2
        show_help
        return 1
    fi

    ###########################################################################
    # Config file location
    ###########################################################################
    local cfg_file="$MINSAR_HOME/minsar/defaults/job_defaults.cfg"
    if [[ ! -f "$cfg_file" ]]; then
        echo "Error: job_defaults.cfg not found at $cfg_file" >&2
        return 1
    fi

    # 1) Read header line
    local header
    header="$(grep -v '^#' "$cfg_file" | grep -v '^-*$' | head -1)"

    # 2) Convert header into an array
    local -a header_array
    read -ra header_array <<< "$header"

    # 3) Find the zero-based index of param_name
    local param_index=-1
    for i in "${!header_array[@]}"; do
        if [[ "${header_array[$i]}" == "$param_name" ]]; then
            param_index=$i
            break
        fi
    done

    if [[ $param_index -lt 0 ]]; then
        echo "Error: Parameter '$param_name' not found in header of $cfg_file." >&2
        return 1
    fi

    # 4) Find the line whose first column == _jobname
    #    (We skip header line with NR>1)
    local line
    line="$(
      awk -v jname="$_jobname" '
        NR>1 && $1==jname {print $0}
      ' "$cfg_file"
    )"

    if [[ -z "$line" ]]; then
        echo "Error: No matching line found for jobname '$_jobname' in $cfg_file." >&2
        return 1
    fi

    # 5) Extract the value from the found line
    #    Because AWK uses 1-based indexing, we do param_index+1
    local value
    value="$(echo "$line" | awk -v col=$((param_index+1)) '{print $col}')"

    # 6) Print the result
    echo "$value"
}

#####################################################################
# Function to exttract hvGalapagos from hvGalapagosSenA106/mintpy
# Works for both relative paths (StromboliSenD124/...) and absolute paths (/data/HDF5EOS/StromboliSenD124/...)
get_base_projectname() {
    local file_path="$1"
    local dir_name
    # Patterns to match (order matters - check longer patterns first)
    local patterns=("Alos2A" "Alos2D" "NisarA" "NisarD" "SenA" "SenD" "CskA" "CskD" "TsxA" "TsxD" "AlosA" "AlosD")

    # Find the path component that contains a sensor pattern (handles absolute paths)
    dir_name=""
    while IFS= read -r -d '/' segment; do
        [[ -z "$segment" ]] && continue
        for pattern in "${patterns[@]}"; do
            if [[ "$segment" == *"$pattern"* ]]; then
                dir_name="$segment"
                break 2
            fi
        done
    done <<< "${file_path}/"
    # Fallback: first path component (original behavior for relative paths)
    [[ -z "$dir_name" ]] && dir_name=$(echo "$file_path" | cut -d'/' -f1)

    for pattern in "${patterns[@]}"; do
        if [[ "$dir_name" == *"$pattern"* ]]; then
            # Extract everything before the pattern
            echo "${dir_name%%$pattern*}"
            return 0
        fi
    done

    # If no pattern found, return the original directory name
    echo "$dir_name"
}
#####################################################################
# Function: ensure_minsar_environment
# Usage: ensure_minsar_environment [SCRIPT_DIR]
# Description: Ensures MINSAR_HOME and environment are set up
#              If SCRIPT_DIR is not provided, attempts to determine it from BASH_SOURCE
function ensure_minsar_environment() {
    # If MINSAR_HOME is already set and valid, do nothing
    if [[ -n "$MINSAR_HOME" && -d "$MINSAR_HOME" ]]; then
        return 0
    fi
    
    # Determine script directory if not provided
    local script_dir="${1:-}"
    minsar_home="$(dirname "$(dirname "$script_dir")")"
    export MINSAR_HOME="$minsar_home"
    cd $MINSAR_HOME 
    unset PYTHONPATH 
    source setup/platforms_defaults.bash 
    source setup/environment.bash 
    export PATH=$ISCE_STACK/topsStack:$PATH
    cd - 
}

#####################################################################
# Function: write_insarmaps_iframe
# Usage: write_insarmaps_iframe <url> <file_path>
# Description: Creates an iframe.html file at the specified file path with the provided insarmaps URL
# Example: write_insarmaps_iframe "http://..." "/path/to/pic/iframe.html"
function write_insarmaps_iframe() {
    local url="$1"
    local file_path="$2"
    
    if [[ -z "$url" || -z "$file_path" ]]; then
        echo "Error: write_insarmaps_iframe requires both url and file_path arguments" >&2
        return 1
    fi
    
    # Create directory if it doesn't exist
    local dir_path
    dir_path="$(dirname "$file_path")"
    mkdir -p "$dir_path"
    
    # Create iframe.html file
    cat > "${file_path}" << EOF
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>InSAR Map Viewer</title>
</head>
<body>
    <iframe
        src="${url}"
        width="100%"
        height="600"
        style="border: none;">
    </iframe>
</body>
</html>
EOF
    
    echo "Created iframe.html at ${file_path}"
}

#####################################################################
# Function: write_framepage_url
# Usage: write_framepage_url <dir>
# Description: Creates URLs for *html files
# Example: write_framepage_url hvGalapagago
function write_framepage_url() {
    if [[ "$1" == "--help" || "$1" == "-h" ]]; then
        helptext="            \n\
  write_framepage_url:  Creates URLs for *html files in the specified directory, writes to upload_urls.log \n\
                                                 \n\
  Examples:                                      \n\
     write_framepage_url hvGalapagos             \n\
"
        printf "$helptext"
        return
    fi
    local project_dir="$1"
    
    local REMOTE_DIR=/data/HDF5EOS/
    # Find all *html files in the directory
    local html_files=()
    shopt -s nullglob
    html_files=( ${project_dir}/*.html )

    if [[ ${#html_files[@]} -eq 0 ]]; then
        echo "Warning: No HTML files found in directory '$dir'" >&2
        return 0
    fi
    
    # Create output file path
    local output_file="${project_dir}/upload_urls.log"
    rm -f $output_file
    
    # Create array of URLs
    local frame_urls=()
    for html_file in "${html_files[@]}"; do
        local url="http://${REMOTEHOST_DATA}${REMOTE_DIR}/${html_file}"
        frame_urls+=("$url")
    done
    
    # Write URLs to upload_urls.log
    printf '%s\n' "${frame_urls[@]}" > "$output_file"

    echo "Wrote ${#frame_urls[@]} URL(s) to ${output_file}"
}

# Print False | login_node | compute_node (via minsar.utils.system_utils).
minsar_are_we_on_slurm_system() {
    python3 -c 'from minsar.utils.system_utils import are_we_on_slurm_system; r = are_we_on_slurm_system(); print(r if r else "False")'
}

# Job scheme singleJob_singleNode (--single-node), for the commands that run a whole workflow.
# On a compute node the run is local and sized for that node. On a login node with the scheme the
# command line is submitted as one job (walltime: ROW of job_defaults.cfg or --walltime) and the shell exits.
# Usage: minsar_single_node_dispatch COMMAND WALLTIME_ROW "$@"
minsar_single_node_dispatch() {
    local app="$1"
    local walltime_row="$2"
    shift 2
    local single_node=0
    local walltime=""
    local queue=""
    local datasets=0
    local command=("$app")
    local arg
    local NODE_WHERE="" NODE_QUEUE=""

    if [[ "${JOB_SUBMISSION_SCHEME:-}" == "singleJob_singleNode" ]]; then single_node=1; fi
    while [[ $# -gt 0 ]]; do
        arg="$1"
        case "$arg" in
            --single-node) single_node=1; command+=("$arg") ;;
            --walltime)    walltime="${2-}"; shift ;;
            --walltime=*)  walltime="${arg#*=}" ;;
            --queue)       queue="${2-}"; command+=("$arg" "${2-}"); shift ;;
            --*)           command+=("$arg") ;;
            *)             command+=("$arg"); datasets=$((datasets + 1)) ;;
        esac
        [[ $# -eq 0 ]] || shift
    done

    eval "$(node_resources.py --shell | grep -E "^NODE_(WHERE|QUEUE)=")"
    if [[ "$NODE_WHERE" == "compute_node" ]]; then
        export JOB_SUBMISSION_SCHEME=singleJob_singleNode
        if [[ -n "$NODE_QUEUE" ]]; then
            if [[ -n "$queue" && "$queue" != "$NODE_QUEUE" ]]; then echo "--queue $queue ignored on a node of queue $NODE_QUEUE"; fi
            export QUEUENAME="$NODE_QUEUE" MINSAR_NODE_QUEUE="$NODE_QUEUE"
        fi
        return 0
    fi
    if [[ "$single_node" == 0 ]]; then return 0; fi
    export JOB_SUBMISSION_SCHEME=singleJob_singleNode
    if [[ "$NODE_WHERE" != "login_node" ]]; then return 0; fi

    local job_name="${app%.*}"
    if [[ "$app" == minsarIsce3App.bash ]]; then job_name="minsarIsce3"; fi
    local submit=(submit_single_node_job.py "$job_name" --walltime-row "$walltime_row" --queue "${queue:-${QUEUENAME:-}}")
    if [[ -n "$walltime" ]]; then submit+=(--walltime "$walltime"); fi
    if [[ "$app" == run_minsar* ]]; then submit+=(--datasets "${MINSAR_SINGLE_NODE_DATASETS:-$datasets}"); fi
    if [[ "$app" == minsarApp.bash && "${command[1]-}" == *.template ]]; then
        minsar_single_node_run_workflow "${submit[@]}" -- "${command[@]}"
        exit $?
    fi
    # minsarIsce3App.bash on a template: job file, .o/.e and the command in the log go to the
    # project directory now; the job does not log the command again
    local project_dir=""
    if [[ "$app" == minsarIsce3App.bash ]] && [[ "${command[1]-}" == *.template ]]; then
        project_dir="$SCRATCHDIR/$(basename "${command[1]}" .template)"
        command[1]="$(cd "$(dirname "${command[1]}")" && pwd)/$(basename "${command[1]}")"
        command=(env MINSAR_COMMAND_LOGGED=1 "${command[@]}")
        mkdir -p "$project_dir"
    fi
    local return_code=0
    (if [[ -n "$project_dir" ]]; then cd "$project_dir"; fi; "${submit[@]}" -- "${command[@]}") || return_code=$?
    if [[ -n "$project_dir" && "$return_code" == 0 ]]; then
        local project_log="$project_dir/log"
        local shown=("${command[@]:2}")
        shown[1]="${shown[1]/#${TEMPLATES:-\/nonexistent}/\$TE}"
        shown[1]="${shown[1]/#${SAMPLESDIR:-\/nonexistent}/\$SAMPLESDIR}"
        printf '%s\n%s * %s\n' "#############################################################################################" "$(date +"%Y%m%d:%H-%M")" "${shown[*]}" >> "$project_log"
    fi
    exit "$return_code"
}

# minsarApp.bash TEMPLATE --single-node on a login node: job file, .o/.e and the command in the log go to the project
# directory. run_workflow.bash submits the job and waits; after a timeout it resubmits it from the step it reached
# (update_single_node_jobfile.py). The job needs neither --single-node (set on a compute node) nor --clean-start (done here).
# Usage: minsar_single_node_run_workflow SUBMIT_COMMAND ... -- minsarApp.bash TEMPLATE OPTIONS ...
minsar_single_node_run_workflow() {
    local submit=()
    while [[ "$1" != "--" ]]; do submit+=("$1"); shift; done
    shift
    local template_file="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
    local project_dir="$SCRATCHDIR/$(basename "$2" .template)"
    local options=() arg clean_start=0
    for arg in "${@:3}"; do
        case "$arg" in
            --single-node) ;;
            --clean-start) clean_start=1 ;;
            *)             options+=("$arg") ;;
        esac
    done
    if [[ "$clean_start" == 1 ]]; then
        echo "$(date +"%Y%m%d:%H-%M") * Removing existing project directory (--clean-start): $project_dir"
        rm -rf "$project_dir"
    fi
    mkdir -p "$project_dir"
    cd "$project_dir" || return 1
    "${submit[@]}" --write-only -- env MINSAR_COMMAND_LOGGED=1 "$1" "$template_file" "${options[@]}" || return 1

    local shown="${MINSAR_CLI_COMMAND_AOI:-}"
    if [[ -z "$shown" ]]; then
        local shown_template="${template_file/#${TEMPLATES:-\/nonexistent}/\$TE}"
        shown="$1 ${shown_template/#${SAMPLESDIR:-\/nonexistent}/\$SAMPLESDIR} ${*:3}"
    fi
    printf '%s\n%s * %s\n' "#############################################################################################" "$(date +"%Y%m%d:%H-%M")" "$shown" >> "$project_dir/log"
    run_workflow.bash --jobfile "$project_dir/${submit[1]}.job"
}

# True when we should wrap a script-style run as one SLURM .job (HPC login, not already in a job).
minsar_should_use_slurm_jobfile() {
    local status
    status=$(minsar_are_we_on_slurm_system 2>/dev/null || echo "False")
    [[ "$status" == "login_node" && -z "${SLURM_JOB_ID:-}" ]]
}

# Resolve insarmaps.log path (DATA_DIR pic/, WORK_DIR, or DATA_DIR root).
minsar_insarmaps_log_path() {
    local data_dir="$1"
    local work_dir="$2"

    [[ -n "$data_dir" && -n "$work_dir" ]] || return 1
    if [[ -d "${data_dir}/pic" && -f "${data_dir}/pic/insarmaps.log" ]]; then
        echo "${data_dir}/pic/insarmaps.log"
    elif [[ -f "${work_dir}/insarmaps.log" ]]; then
        echo "${work_dir}/insarmaps.log"
    elif [[ -f "${data_dir}/insarmaps.log" ]]; then
        echo "${data_dir}/insarmaps.log"
    else
        return 1
    fi
}

# Print the InsarMaps URLs after ingest (--submit on any platform).
ingest_print_insarmaps_urls() {
    local data_dir="$1"
    local work_dir="$2"
    local log_file url f

    [[ -n "$data_dir" && -n "$work_dir" ]] || return 0

    if log_file=$(minsar_insarmaps_log_path "$data_dir" "$work_dir" 2>/dev/null); then
        :
    else
        for f in \
            "${work_dir}/ingest_insarmaps_"*.o \
            "${work_dir}/stdout_ingest_insarmaps/ingest_insarmaps_"*.o; do
            [[ -f "$f" ]] || continue
            url=$(grep -E '^https?://' "$f" | grep '/start/' | tail -1)
            if [[ -n "$url" ]]; then
                echo ""
                echo "InsarMaps at:"
                grep -E '^https?://' "$f" | grep '/start/' | sort -u
                return 0
            fi
        done
        return 0
    fi

    [[ -f "$log_file" ]] || return 0
    url=$(grep -E '^https?://' "$log_file" | tail -1)
    [[ -n "$url" ]] || return 0

    echo ""
    echo "InsarMaps at:"
    grep -E '^https?://' "$log_file" | sort -u
}

# resolve_ingest_suffix_auto DATA_DIR  -> prints coh075, coh085, ... from minTempCoh
# MiaplPy ingest (network_*): miaplpy.timeseries.minTempCoh from ../miaplpyApp.cfg
# MintPy-only fallback: mintpy.networkInversion.minTempCoh in DATA_DIR/smallbaselineApp.cfg
# Uses the last matching line (cfg files often duplicate keys; last value wins in MintPy).
resolve_ingest_suffix_auto() {
    local data_dir="$1"
    local coh=""
    local miaplpy_cfg mintpy_cfg
    data_dir="${data_dir%/}"
    miaplpy_cfg="$(cd "$(dirname "$data_dir")" && pwd)/miaplpyApp.cfg"
    mintpy_cfg="${data_dir}/smallbaselineApp.cfg"

    if [[ -f "$miaplpy_cfg" ]]; then
        coh=$(awk -F= '/^[[:space:]]*miaplpy\.timeseries\.minTempCoh[[:space:]]*=/ {
            gsub(/[[:space:]]/, "", $2); gsub(/#.*/, "", $2); val=$2
        } END { if (val != "") print val }' "$miaplpy_cfg")
    fi
    if [[ -z "$coh" || "$coh" == "auto" ]]; then
        if [[ -f "$mintpy_cfg" ]]; then
            coh=$(awk -F= '/^[[:space:]]*mintpy\.networkInversion\.minTempCoh[[:space:]]*=/ {
                gsub(/[[:space:]]/, "", $2); gsub(/#.*/, "", $2); val=$2
            } END { if (val != "") print val }' "$mintpy_cfg")
        fi
    fi
    if [[ -z "$coh" || "$coh" == "auto" ]]; then
        if [[ ! -f "$miaplpy_cfg" && ! -f "$mintpy_cfg" ]]; then
            echo "resolve_ingest_suffix_auto: need $miaplpy_cfg or $mintpy_cfg" >&2
            return 1
        fi
        coh="0.5"
    fi
    python3 -c "v=float('${coh}'); print(f'coh{int(round(v*100)):03d}')"
}