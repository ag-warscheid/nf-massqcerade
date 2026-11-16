#!/usr/bin/env python3
"""Summarize a Skyline precursor-level BSA report using the standard library."""
import argparse
import csv
import json
import math

REQUIRED = ('PeptideSequence', 'PrecursorCharge', 'BestRetentionTime', 'TotalArea',
            'MaxHeight', 'MaxFwhm', 'MinStartTime', 'MaxEndTime')


def number(value):
    if value is None or value.strip() in ('', '#N/A', 'N/A', 'NA', 'NaN'):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def summarize(report):
    peptides = []
    seen = set()
    detected_peptides = set()
    with open(report, newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        missing = set(REQUIRED) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Skyline report is missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            key = (row['PeptideSequence'], row['PrecursorCharge'])
            if not all(key):
                raise ValueError('PeptideSequence and PrecursorCharge must not be empty')
            if key in seen:
                raise ValueError(f'Duplicate precursor {key}: use a clean, single-run, single-label precursor report')
            seen.add(key)
            values = {column: number(row.get(column)) for column in REQUIRED[2:]}
            rt, area = values['BestRetentionTime'], values['TotalArea']
            detected = rt is not None and rt >= 0 and area is not None and area > 0
            start, end = values['MinStartTime'], values['MaxEndTime']
            # Integration-boundary asymmetry is a proxy, NOT tailing at a height threshold.
            shape = ((end - rt) / (rt - start)
                     if detected and start is not None and end is not None and start < rt < end
                     else None)
            if detected:
                detected_peptides.add(key[0])
            peptides.append({
                'peptide': key[0],
                'precursor_charge': key[1],
                'detected': detected,
                'retention_time_min': rt if detected else None,
                'intensity_area': area if detected else None,
                'peak_height': values['MaxHeight'] if detected else None,
                'peak_width_fwhm_min': values['MaxFwhm'] if detected else None,
                'boundary_asymmetry': shape,
            })
    peptides.sort(key=lambda peptide: (peptide['peptide'], peptide['precursor_charge']))
    target_peptides = {peptide for peptide, _ in seen}
    if not detected_peptides:
        status = 'no_detected_peptides'
    elif detected_peptides == target_peptides:
        status = 'ok'
    else:
        status = 'missing_peptides'
    summary = {
        'qc_type': 'bsa',
        'status': status,
        'results': peptides,
    }
    return summary, peptides


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True)
    parser.add_argument('--rawfile', required=True)
    parser.add_argument('--summary', required=True)
    parser.add_argument('--peptides', required=True)
    args = parser.parse_args()
    summary, peptides = summarize(args.report)
    summary.update(rawfile=args.rawfile)
    with open(args.summary, 'w', encoding='utf-8') as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)
        handle.write('\n')
    columns = ('peptide', 'precursor_charge', 'detected', 'retention_time_min',
               'intensity_area', 'peak_height', 'peak_width_fwhm_min', 'boundary_asymmetry')
    with open(args.peptides, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, delimiter='\t')
        writer.writeheader()
        writer.writerows(peptides)


if __name__ == '__main__':
    main()
