#!/usr/bin/env python3
"""Summarize a Skyline precursor-level BSA report using the standard library."""
import argparse
import csv
import json
import math
from collections import defaultdict
from statistics import median

REQUIRED = ('PeptideSequence', 'PrecursorCharge', 'BestRetentionTime', 'TotalArea',
            'MaxHeight', 'MaxFwhm', 'MinStartTime', 'MaxEndTime')


def number(value):
    if value is None or value.strip() in ('', '#N/A', 'N/A', 'NA', 'NaN'):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def middle(values):
    available = [value for value in values if value is not None]
    return median(available) if available else None


def summarize(report):
    groups = defaultdict(list)
    seen = set()
    with open(report, newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        # Peak height is optional: the supplied BSA-QC report does not export it.
        missing = (set(REQUIRED) - {'MaxHeight'}) - set(reader.fieldnames or [])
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
            groups[key[0]].append(dict(values, detected=detected, shape=shape))
    peptides = []
    for peptide, targets in sorted(groups.items()):
        detected = [target for target in targets if target['detected']]
        peptides.append({
            'peptide': peptide,
            'target_precursors': len(targets),
            'detected_precursors': len(detected),
            'retention_time_min': middle([target['BestRetentionTime'] for target in detected]),
            'intensity_area': sum(target['TotalArea'] for target in detected) if detected else None,
            'peak_height': middle([target['MaxHeight'] for target in detected]),
            'peak_width_fwhm_min': middle([target['MaxFwhm'] for target in detected]),
            'boundary_asymmetry': middle([target['shape'] for target in detected]),
        })
    detected = [peptide for peptide in peptides if peptide['detected_precursors']]
    summary = {
        'qc_type': 'bsa',
        'status': 'ok' if detected else 'no_detected_peptides',
        'target_peptides': len(peptides),
        'detected_peptides': len(detected),
        'peptides': peptides,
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
    columns = ('peptide', 'target_precursors', 'detected_precursors', 'retention_time_min',
               'intensity_area', 'peak_height', 'peak_width_fwhm_min', 'boundary_asymmetry')
    with open(args.peptides, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, delimiter='\t')
        writer.writeheader()
        writer.writerows(peptides)


if __name__ == '__main__':
    main()
