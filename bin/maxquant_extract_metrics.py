#!/usr/bin/env python3
"""Extract HeLa QC metrics from a MaxQuant txt folder using the standard library.

Ported from the automq metrics extraction by Julian Bender <[EMAIL]>.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import statistics

REQUIRED_FILES = ('evidence.txt', 'proteinGroups.txt', 'msms.txt', 'msmsScans.txt')
REQUIRED = ('Reverse', 'Potential contaminant', 'Intensity', 'Charge', 'Modifications',
            'Retention time', 'Retention length', 'MS/MS count', 'Uncalibrated mass error [ppm]',
            'Mass error [ppm]', 'Peptide ID', 'Protein group IDs')
HELA_STATUSES = ('ok', 'no_identifications')


def number(value):
    if value is None or value.strip() in ('', 'NaN', 'nan', 'N/A', 'NA', '#N/A'):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def finite(value):
    return value if value is not None and math.isfinite(value) else None


def log2(value):
    return math.log2(value) if value is not None and value > 0 else None


def mean(values):
    return statistics.fmean(values) if values else None


def sem(values):
    return statistics.stdev(values) / math.sqrt(len(values)) if len(values) > 1 else None


def quantile(values, q):
    """Linear interpolation between closest ranks (the pandas default)."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def percent(count, total):
    return count * 100 / total if total else None


def check_files(txt):
    missing = [name for name in REQUIRED_FILES if not (Path(txt) / name).is_file()]
    if missing:
        raise FileNotFoundError(f"MaxQuant txt folder {txt} is missing: {', '.join(missing)}")


def read_evidence(path):
    with open(path, newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        missing = set(REQUIRED) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"evidence.txt is missing columns: {', '.join(sorted(missing))}")
        # Decoy hits are not part of any metric.
        return [row for row in reader if row['Reverse'] != '+']


def evidence_metrics(rows):
    total = len(rows)
    contaminant = [row['Potential contaminant'] == '+' for row in rows]
    intensities = [number(row['Intensity']) for row in rows]
    sample_intensity = [i for i, c in zip(intensities, contaminant) if i is not None and not c]
    contaminant_intensity = [i for i, c in zip(intensities, contaminant) if i is not None and c]
    intensity_sum = sum(sample_intensity) + sum(contaminant_intensity)

    charges = [number(row['Charge']) for row in rows]
    msms_counts = [number(row['MS/MS count']) for row in rows]
    modifications = [row['Modifications'] for row in rows]
    uncalibrated = [v for v in (number(row['Uncalibrated mass error [ppm]']) for row in rows) if v is not None]
    calibrated = [v for v in (number(row['Mass error [ppm]']) for row in rows) if v is not None]

    retention = [(number(row['Retention time']), number(row['Retention length'])) for row in rows]
    retention = [(rt, length) for rt, length in retention if rt is not None]
    max_rt = max((rt for rt, _ in retention), default=None)

    ids_over_rt = {}
    length_over_rt = {}
    if max_rt:
        for rt, length in retention:
            # Both profiles share bins: RT as a percentage of the maximum RT, rounded.
            rt_bin = round(100 * rt / max_rt)
            ids_over_rt[rt_bin] = ids_over_rt.get(rt_bin, 0) + 1
            if length is not None:
                length_over_rt.setdefault(rt_bin, []).append(round(length, 2))

    metrics = {
        'contaminant_intensity_percent': percent(sum(contaminant_intensity), intensity_sum),
        'log2_mean_intensity_sample': log2(mean(sample_intensity)),
        'log2_sem_intensity_sample': log2(sem(sample_intensity)),
        'log2_mean_intensity_contaminant': log2(mean(contaminant_intensity)),
        'log2_sem_intensity_contaminant': log2(sem(contaminant_intensity)),
        'modified_peptides_percent': percent(sum(m != 'Unmodified' for m in modifications), total),
        'acetyl_protein_nterm_peptides_percent':
            percent(sum('Acetyl (Protein N-term)' in m for m in modifications), total),
        'oxidation_m_peptides_percent': percent(sum('Oxidation (M)' in m for m in modifications), total),
        'ids_over_relative_rt': [{'relative_rt_percent': key, 'count': ids_over_rt[key]}
                                 for key in sorted(ids_over_rt)],
        'mean_retention_length_over_relative_rt': [
            {'relative_rt_percent': key, 'mean_retention_length_min': mean(length_over_rt[key])}
            for key in sorted(length_over_rt)],
    }
    for count in (1, 2, 3):
        metrics[f'msms_count_{count}_percent'] = percent(sum(c == count for c in msms_counts), total)
    metrics['msms_count_gt3_percent'] = percent(sum(c is not None and c > 3 for c in msms_counts), total)
    for name, values in (('uncalibrated', uncalibrated), ('calibrated', calibrated)):
        metrics[f'{name}_mass_error_ppm_q25'] = quantile(values, 0.25)
        metrics[f'{name}_mass_error_ppm_median'] = quantile(values, 0.5)
        metrics[f'{name}_mass_error_ppm_q75'] = quantile(values, 0.75)
    metrics['peptide_count'] = len({row['Peptide ID'] for row in rows if row['Peptide ID']})
    metrics['protein_group_count'] = len({row['Protein group IDs'] for row in rows if row['Protein group IDs']})
    for charge in (1, 2, 3, 4):
        metrics[f'charge_{charge}_percent'] = percent(sum(c == charge for c in charges), total)
    metrics['charge_gt4_percent'] = percent(sum(c is not None and c > 4 for c in charges), total)
    metrics['max_retention_time_min'] = max_rt
    return {key: finite(value) if isinstance(value, float) else value for key, value in metrics.items()}


def summarize(txt):
    check_files(txt)
    rows = read_evidence(Path(txt) / 'evidence.txt')
    return {
        'qc_type': 'hela',
        'status': 'ok' if rows else 'no_identifications',
        'results': evidence_metrics(rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--txt', required=True, help='MaxQuant txt folder')
    parser.add_argument('--rawfile', required=True)
    parser.add_argument('--summary', required=True)
    args = parser.parse_args()
    summary = summarize(args.txt)
    summary.update(rawfile=args.rawfile)
    with open(args.summary, 'w', encoding='utf-8') as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)
        handle.write('\n')


if __name__ == '__main__':
    main()
