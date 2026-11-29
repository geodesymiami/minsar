#!/usr/bin/env python3
"""
Write a product folder's overlay URLs to urls.log.

The overlay is a page of insarmaps, <insarmaps host>/overlay/<folder>, the host being
the one the folder's insarmaps.log names and <folder> the folder's path under the data
server's /data/HDF5EOS/ (its last two path parts). urls.log gets that URL, and the same
with ?layout=matrix when the folder has matrix.html. The folder is the one holding the
HTML files of a directory or glob pattern.
"""
import os
import re
import sys
import glob
import argparse
from pathlib import Path

from minsar.objects import message_rsmas


def create_parser():
    """Create argument parser."""
    parser = argparse.ArgumentParser(
        description="Write a product folder's overlay URLs (insarmaps' /overlay/<folder>) to urls.log.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    write_insarmaps_framepage_urls.py hvGalapagos
    write_insarmaps_framepage_urls.py hvGalapagos/*html
    write_insarmaps_framepage_urls.py hvGalapagos/*html --outdir hvGalapagos
    cd hvGalapagos; write_insarmaps_framepage_urls.py *html
        """
    )

    parser.add_argument('input', nargs='?', default=None,
                       help='Directory name or glob pattern for HTML files (default: *.html in current directory)')
    parser.add_argument('--outdir', default=None,
                       help='Output directory for urls.log (default: directory containing HTML files)')

    return parser

def cmd_line_parse(iargs=None):
    """Parse command line arguments."""
    parser = create_parser()
    inps = parser.parse_args(args=iargs)
    return inps

def find_html_files(input_path, cwd):
    """Find HTML files based on input path or pattern."""
    html_files = []

    if input_path is None:
        # No input: look for *.html in current directory
        html_files = glob.glob(os.path.join(cwd, '*.html'))
    else:
        # Check if input is a directory
        if os.path.isdir(input_path):
            # Input is a directory: find all *.html files in it
            html_files = glob.glob(os.path.join(input_path, '*.html'))
        elif os.path.isfile(input_path):
            # Input is a single file
            if input_path.endswith('.html'):
                html_files = [input_path]
            else:
                print(f"Warning: File '{input_path}' does not have .html extension")
        else:
            # Input might be a glob pattern or doesn't exist yet
            # Try to expand it as a glob pattern
            if not os.path.isabs(input_path):
                # Relative path: try from current directory
                pattern = os.path.join(cwd, input_path)
            else:
                pattern = input_path

            html_files = glob.glob(pattern)

            # If no files found and it looks like a directory name (no extension, no wildcards)
            if not html_files and '*' not in input_path and '.' not in os.path.basename(input_path):
                # Treat as directory name
                if not os.path.isabs(input_path):
                    dir_path = os.path.join(cwd, input_path)
                else:
                    dir_path = input_path
                html_files = glob.glob(os.path.join(dir_path, '*.html'))

    # Convert to absolute paths and sort
    html_files = [os.path.abspath(f) for f in html_files]
    html_files.sort()

    return html_files

def determine_output_dir(html_files, input_path, cwd, outdir_arg):
    """Determine output directory for urls.log."""
    if outdir_arg:
        return os.path.abspath(outdir_arg)

    if not html_files:
        if input_path and os.path.isdir(input_path):
            return os.path.abspath(input_path)
        return cwd

    return os.path.dirname(html_files[0])


def insarmaps_log_origin(log_path):
    """scheme://host of the first URL in an insarmaps.log, or None."""
    if not os.path.isfile(log_path):
        return None
    with open(log_path, encoding='utf-8', errors='replace') as handle:
        for line in handle:
            match = re.match(r'\s*(https?://[^/\s?#]+)', line)
            if match:
                return match.group(1)
    return None


def create_urls(html_files, project_dir):
    """The folder's overlay URL, and its matrix layout when the folder has matrix.html."""
    project_dir_abs = os.path.abspath(project_dir)
    parts = os.path.normpath(project_dir_abs).split(os.sep)
    project_name = '/'.join(parts[-2:]) if len(parts) >= 2 else parts[-1]
    log_path = os.path.join(project_dir_abs, 'insarmaps.log')
    origin = insarmaps_log_origin(log_path)
    if not origin:
        raise SystemExit(f"No URL in {log_path}")

    url = f"{origin}/overlay/{project_name}"
    frame_urls = [url]
    if any(os.path.basename(f) == 'matrix.html' for f in html_files):
        frame_urls.append(url + '?layout=matrix')
    return frame_urls


def main(iargs=None):
    """Main function."""
    inps = cmd_line_parse(iargs)

    if iargs is not None:
        input_arguments = iargs
    else:
        input_arguments = sys.argv[1::]

    message_rsmas.log(os.getcwd(), os.path.basename(__file__) + ' ' + ' '.join(input_arguments))

    cwd = os.getcwd()
    html_files = find_html_files(inps.input, cwd)

    out_dir = inps.outdir if inps.outdir else cwd
    out_dir = os.path.abspath(out_dir)
    output_file = os.path.join(out_dir, 'urls.log')
    if os.path.exists(output_file):
        os.remove(output_file)
    project_dir = os.path.dirname(html_files[0])

    frame_urls = create_urls(html_files, project_dir)

    # write URLs
    with open(output_file, 'w') as f:
        for url in frame_urls:
            f.write(url + '\n')

    print(f"Wrote URL(s) to {output_file}")

    return 0

if __name__ == '__main__':
    exit(main())
