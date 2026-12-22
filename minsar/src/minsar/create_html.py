#!/usr/bin/env python3
# Authors:  Falk Amelung
# This script creates an index.html file o display mintpy results.
############################################################
import os, shutil
import glob
import re
import pathlib
import fnmatch
from mintpy.utils import readfile
from minsar.objects import message_rsmas

########################################################
def build_html(directory_path):
    from pdf2image import convert_from_path
    print('DIRECTORY_PATH:', directory_path )
    file_list = [file for file in os.listdir(directory_path) if file.lower().endswith(('.png', '.pdf','.kmz','.template'))]
    pdf_files = [file for file in file_list if file.lower().endswith('.pdf')]
    kmz_files = [file for file in file_list if file.lower().endswith('.kmz')]
    template_files = [file for file in file_list if file.lower().endswith('.template')]

    # keep copy of directory name for later display
    orig_dir = os.path.relpath(directory_path, os.getcwd())

    os.chdir(directory_path)

    # Convert each PDF file to PNG
    for pdf_file in pdf_files:
        images = convert_from_path(pdf_file)
        for i, image in enumerate(images):
            # Get the base name of the PDF file without the extension
            base_name = os.path.splitext(os.path.basename(pdf_file))[0]
            # Add the .png extension
            png_file = f'{base_name}.png'
            image.save(png_file, 'PNG')

    file_list = [file for file in os.listdir(directory_path) if file.lower().endswith(('.png', '.pdf','.template'))]
    png_files = [file for file in file_list if file.lower().endswith('.png')]

    # Check if there are any PNG files in the directory
    if not png_files:
        print("No PNG files found in the specified directory.")
        return

    # Radar image, then its geo image. temporalCoherence_lowpass_gaussian is useful for
    # MiaplPy DS, where it removes isolated high-temporal-coherence pixels.
    preferred_order = ['velocity.png', 'geo_velocity.png',
                       'temporalCoherence.png', 'geo_temporalCoherence.png',
                       'temporalCoherence_lowpass_gaussian.png', 'geo_temporalCoherence_lowpass_gaussian.png',
                       'mask.png',
                       'maskTempCoh.png', 'geo_maskTempCoh.png',
                       'maskTempCoh_lowpass_gaussian.png', 'geo_maskTempCoh_lowpass_gaussian.png',
                       'maskPS.png', 'geo_maskPS.png',
                       'avgSpatialCoherence.png', 'geo_avgSpatialCoherence.png',
                       'avgSpatialCoh.png', 'geo_avgSpatialCoh.png',
                       'phaseSimilarity.png', 'geo_phaseSimilarity.png',
                       'recommendedDensity.png', 'geo_recommendedDensity.png',
                       'persistentScattererDensity.png', 'geo_persistentScattererDensity.png',
                       'waterMask.png', 'geo_waterMask.png',
                       'conncomp.png',
                       'maskConnComp.png', 'geo_maskConnComp.png',
                       'displacement.png', 'geo_displacement.png',
                       'network.png', 'coherenceHistory.png', 'coherenceMatrix.png', 'rms_timeseries*.png',
                       'numTriNonzeroIntAmbiguity.png', 'geo_numTriNonzeroIntAmbiguity.png',
                       'numInvIfgram.png', 'geo_numInvIfgram.png',
                       'geometryRadar.png', 'geometryGeo.png',
                       'coherence_?.png', 'coherence_??.png',
                       'geo_coherence_?.png', 'geo_coherence_??.png',
                       'unwrapPhase_wrap_?.png', 'unwrapPhase_wrap_??.png',
                       'geo_unwrapPhase_wrap_?.png', 'geo_unwrapPhase_wrap_??.png',
                       'unwrapPhase_?.png', 'unwrapPhase_??.png',
                       'geo_unwrapPhase_?.png', 'geo_unwrapPhase_??.png',
                       'connectComponent_?.png', 'connectComponent_??.png',
                       'geo_connectComponent_?.png', 'geo_connectComponent_??.png',
                       'timeseries_wrap10.png', 'geo_timeseries_wrap10.png',
                       'timeseries_*_wrap10.png', 'geo_timeseries_*_wrap10.png',
                       'timeseries_*_wrap10_?.png', 'geo_timeseries_*_wrap10_?.png']

    def sort_key(filename):
        for i, pattern in enumerate(preferred_order):
            if fnmatch.fnmatch(filename, pattern):
                # Extract the number from the filename
                match = re.search(r'\d+', filename)
                number = int(match.group()) if match else 0
                # Return a tuple with the index of the pattern and the number
                return (i, number)
        return (len(preferred_order), 0)

    png_files.sort(key=sort_key)

    if template_files:
        template_dict = readfile.read_template(template_files[0])
        project_name = template_files[0].split(".")[0]
    else:
        template_dict = {}
        pic_path = pathlib.Path(directory_path).resolve()
        project_name = pic_path.parent.parent.name if pic_path.parent.name == "dolphin" else pic_path.parent.name
    try:
       network_type = template_dict.get('miaplpy.interferograms.networkType', None)
    except:
       network_type = 'single_reference'

    # Create the HTML file with headers and image tags
    html_content = "<html><body>"
    html_content += f'  <h1>{project_name}</h1>\n'

    html_content += f'  <h2>{orig_dir}</h2>\n'
    #if 'miaplpy' in directory_path:
    #   html_content += f'  <h2>network: {network_type}</h2>\n'

    for png_file in png_files:
        header_tag = f'  <h2>{png_file}</h2>\n'
        img_tag = f'<a href="{png_file}"><img src="{png_file}" alt="{png_file}" width="500"></a><br>'
        html_content += header_tag + img_tag

    txt_file = 'reference_date.txt'
    if os.path.isfile(txt_file):
        header_tag = f'  <h2>{txt_file}</h2>\n'
        with open(txt_file, 'r') as file:
            html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    for kmz_file in kmz_files:
        header_tag = f'<h2>{kmz_file}</h2>\n'
        download_link = f'<a href="{kmz_file}" download>Download file.</a>\n'
        html_content += header_tag + download_link

    for viewer in sorted(pathlib.Path(".").glob("backscatter*/index.html")):
        date_images = sorted(viewer.parent.glob("[0-9]" * 8 + ".jpg"))
        if date_images:
            html_content += f'  <h2>Backscatter viewer ({viewer.parent.name})</h2>\n'
            html_content += f'<a href="{viewer.as_posix()}"><img src="{date_images[0].as_posix()}" alt="{viewer.parent.name}" width="500"></a><br>\n'

    for template_file in template_files:
        header_tag = f'  <h2>{template_file}</h2>\n'
        with open(template_file, 'r') as file:
            html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    insarmaps_log = 'insarmaps.log'
    if os.path.isfile(insarmaps_log):
        with open(insarmaps_log) as f:
            lines = f.read().splitlines()
            insarmaps_str = lines[-1] if lines else ""
        if insarmaps_str.startswith('http://') or insarmaps_str.startswith('https://'):
            html_content += (
                '  <div style="margin: 0.5em 0;">\n'
                '    <h2 style="margin: 0; font-weight: bold; font-size: 1.25em;">'
                'insarmaps:</h2>\n'
                f'    <p style="margin: 0; font-weight: normal; font-size: 0.75em;">'
                f'<a href="{insarmaps_str}" target="_blank" rel="noopener" '
                'style="font-weight: normal; font-size: inherit;">'
                f'{insarmaps_str}</a></p>\n'
                '  </div>\n'
            )

    upload_log = 'upload.log'
    if os.path.isfile(upload_log):
        header_tag = f'  <h2>{upload_log}</h2>\n'
        with open(upload_log, 'r') as file:
            html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    minsar_log = 'minsar_log'
    if os.path.isfile(minsar_log):
        header_tag = f'  <h2>{minsar_log}</h2>\n'
        with open(minsar_log, 'r') as file:
            html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    # Close the HTML tags
    html_content += "</body></html>" + "\n"

    # Write the HTML content to a file without spaces
    html_file_path = os.path.join(directory_path, 'index.html')
    with open(html_file_path, 'w') as html_file:
        html_file.write(html_content)

    html_file_path = message_rsmas.insert_environment_variables_into_path( html_file_path )
    print(f"HTML file created: \n{html_file_path}")
    return None

########################################################
def build_sarvey_html(directory_path):
    print('DIRECTORY_PATH:', directory_path )
    directory_path_rel = os.path.relpath(directory_path, os.environ.get('SCRATCHDIR'))

    config_src = os.path.join(os.path.dirname(directory_path), "config.json")
    config_dst = os.path.join(directory_path, "config.json")
    if os.path.exists(config_src):
        print(f"Copying {config_src} to {config_dst}")
        shutil.copy2(config_src, config_dst)
    #logfiles_dir = os.path.normpath(os.path.join(os.path.dirname(directory_path), "..", "logfiles"))
    logfiles_dir = os.path.normpath(os.path.join(os.path.dirname(directory_path)))

    png_file_paths = [file for file in os.listdir(directory_path) if file.lower().endswith(('.png'))]
    json_file_path = [file for file in os.listdir(directory_path) if file.lower().endswith(('.json'))]

    #logfile_path = max( (f for f in glob.iglob(os.path.join(logfiles_dir, "*.log"))
    #                    if "export" not in os.path.basename(f)), key=os.path.getmtime, default=None )
    logfiles_dir = pathlib.Path(logfiles_dir)
    logs = list(logfiles_dir.glob("*.log"))
    if logs:
        logfile_path = max(logs, key=lambda f: f.stat().st_mtime)
        logfile_path = str(logfile_path)   # optional: convert to string
    else:
        logfile_path = None

    insarmaps_log_path = [file for file in os.listdir(directory_path) if file.lower().endswith(('insarmaps.log'))]
    subset_log_path = [file for file in os.listdir(os.path.dirname(os.path.dirname(directory_path)))
                       if file.lower().endswith(('subset_sarvey.log'))]

    parent_dir = os.path.dirname(os.path.dirname(directory_path))

    subset_log_path = [
        os.path.join(parent_dir, file)
        for file in os.listdir(parent_dir)
        if file.lower().endswith("subset_sarvey.log")
    ]

    # keep copy of directory name for later display
    orig_dir = os.path.relpath(directory_path, os.getcwd())

    if logfile_path:
       logfiles_path_rel = os.path.relpath(logfile_path, os.getcwd())
    else:
       logfiles_path_rel=os.getcwd()

    project_name = os.path.basename(os.getcwd())
    os.chdir(directory_path)

    # Check if there are any PNG files in the directory
    if not png_file_paths:
        print("No PNG files found in the specified directory.")
        exit()

    def sort_key(name):
        m = re.match(r'step_(\d+)(?:_|$)', name)
        if m:
            step = int(m.group(1))
        else:
            step = float('inf')  # ensure non-step files go at the end
        return (step, name)

    png_file_paths = sorted(png_file_paths, key=sort_key)

    # Create the HTML file with headers and image tags
    html_content = "<html><body>"
    html_content += f'  <h1>{project_name}</h1>\n'
    html_content += f'  <h2>{orig_dir}</h2>\n'

    for png_file_path in png_file_paths:
        header_tag = f'  <h2>{png_file_path}</h2>\n'
        img_tag = f'<a href="{png_file_path}"><img src="{png_file_path}" alt="{png_file_path}" width="500"></a><br>'
        html_content += header_tag + img_tag

    # add json file
    header_tag = f'  <h2>{json_file_path[0]}</h2>\n'
    with open(json_file_path[0], 'r') as file:
        html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    # add subset log file
    if len(subset_log_path) != 0:
        header_tag = f'  <h2>{os.path.relpath(subset_log_path[0], os.getcwd())}</h2>\n'
        with open(subset_log_path[0], 'r') as file:
            html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    ingest_commands_log = os.path.join(parent_dir, "ingest_commands.log")
    if os.path.isfile(ingest_commands_log):
        header_tag = "  <h2>ingest_commands.log</h2>\n"
        with open(ingest_commands_log, "r") as file:
            html_content += header_tag + "<pre>\n" + file.read() + "</pre>\n"

    # add insarmaps URL
    if len(insarmaps_log_path) != 0:
        with open(insarmaps_log_path[0]) as f:
            lines = f.read().splitlines()
            insarmaps_str = lines[-1] if lines else ""
            # html_content += f'  <h2>{insarmaps_str}</h2>\n'
            html_content += (
                '  <div style="margin: 0.5em 0;">\n'
                '    <h2 style="margin: 0; font-weight: bold; font-size: 1.25em;">'
                'insarmaps:</h2>\n'
                f'    <p style="margin: 0; font-weight: normal; font-size: 0.75em;">'
                f'<a href="{insarmaps_str}" target="_blank" rel="noopener" '
                'style="font-weight: normal; font-size: inherit;">'
                f'{insarmaps_str}</a></p>\n'
                '  </div>\n'
            )
            # add log file
    if logfile_path:
        header_tag = f'  <h2>{os.path.basename(logfile_path)}</h2>\n'
        with open(logfile_path, 'r') as file:
           html_content += header_tag + '<pre>\n' + file.read() + '</pre>\n'

    # Close the HTML tags
    html_content += "</body></html>" + "\n"

    # Write the HTML content to a file without spaces
    html_file_path = os.path.join(directory_path, 'index.html')
    with open(html_file_path, 'w') as html_file:
        html_file.write(html_content)

    html_file_path = message_rsmas.insert_environment_variables_into_path( html_file_path )
    print(f"HTML file created: \n{html_file_path}")
    return None

########################################################
def create_html(inps):

    if not os.path.isabs(inps.dir):
         inps.dir = os.getcwd() + '/' + inps.dir

    # check wehether mintpy/miaplpy or sarvey directory
    pattern = os.path.join(inps.dir, 'step_[01]_*.png')
    if not glob.glob(pattern):
        build_html(inps.dir)
    else:
        build_sarvey_html(inps.dir)

    return None

