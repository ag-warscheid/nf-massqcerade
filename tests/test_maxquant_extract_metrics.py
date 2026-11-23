import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'bin/maxquant_extract_metrics.py'
spec = importlib.util.spec_from_file_location('maxquant_extract_metrics', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

COLUMNS = module.REQUIRED


def evidence(rows):
    lines = ['\t'.join(COLUMNS)]
    for row in rows:
        values = {'Reverse': '', 'Potential contaminant': '', 'Intensity': '', 'Charge': '2',
                  'Modifications': 'Unmodified', 'Retention time': '', 'Retention length': '',
                  'MS/MS count': '1', 'Uncalibrated mass error [ppm]': 'NaN',
                  'Mass error [ppm]': 'NaN', 'Peptide ID': '', 'Protein group IDs': '', **row}
        lines.append('\t'.join(values[column] for column in COLUMNS))
    return '\n'.join(lines) + '\n'


class ExtractTests(unittest.TestCase):
    def summarize(self, rows, files=module.REQUIRED_FILES):
        with tempfile.TemporaryDirectory() as directory:
            for name in files:
                (Path(directory) / name).write_text('')
            if 'evidence.txt' in files:
                (Path(directory) / 'evidence.txt').write_text(evidence(rows))
            return module.summarize(directory)

    def test_metrics(self):
        summary = self.summarize([
            {'Intensity': '100', 'Charge': '2', 'Retention time': '49.6', 'Retention length': '0.5',
             'MS/MS count': '1', 'Mass error [ppm]': '1', 'Uncalibrated mass error [ppm]': '2',
             'Peptide ID': '1', 'Protein group IDs': '1'},
            {'Intensity': '300', 'Charge': '3', 'Retention time': '100', 'Retention length': '1.5',
             'MS/MS count': '2', 'Modifications': 'Acetyl (Protein N-term),Oxidation (M)',
             'Mass error [ppm]': '3',
             'Uncalibrated mass error [ppm]': '4', 'Peptide ID': '2', 'Protein group IDs': '1;2'},
            {'Intensity': '100', 'Potential contaminant': '+', 'Charge': '5', 'Retention time': '100',
             'Retention length': '0.5', 'MS/MS count': '4', 'Modifications': 'Acetyl (Protein N-term)',
             'Peptide ID': '2', 'Protein group IDs': '1'},
            # Decoys are ignored entirely.
            {'Reverse': '+', 'Intensity': '1000000', 'Retention time': '500', 'Peptide ID': '9'},
        ])
        self.assertEqual(summary['qc_type'], 'hela')
        self.assertEqual(summary['status'], 'ok')
        results = summary['results']
        self.assertEqual(results['contaminant_intensity_percent'], 20)
        self.assertEqual(results['log2_mean_intensity_sample'], module.math.log2(200))
        self.assertEqual(results['log2_sem_intensity_sample'], module.math.log2(100))
        self.assertEqual(results['log2_mean_intensity_contaminant'], module.math.log2(100))
        self.assertIsNone(results['log2_sem_intensity_contaminant'])
        self.assertAlmostEqual(results['modified_peptides_percent'], 200 / 3)
        self.assertAlmostEqual(results['oxidation_m_peptides_percent'], 100 / 3)
        # Acetylated peptides count even when they carry further modifications.
        self.assertAlmostEqual(results['acetyl_protein_nterm_peptides_percent'], 200 / 3)
        # 49.6 % rounds into bin 50 for both RT profiles.
        self.assertEqual(results['ids_over_relative_rt'], [
            {'relative_rt_percent': 50, 'count': 1}, {'relative_rt_percent': 100, 'count': 2}])
        self.assertEqual(results['mean_retention_length_over_relative_rt'], [
            {'relative_rt_percent': 50, 'mean_retention_length_min': 0.5},
            {'relative_rt_percent': 100, 'mean_retention_length_min': 1.0}])
        self.assertAlmostEqual(results['msms_count_1_percent'], 100 / 3)
        self.assertEqual(results['msms_count_3_percent'], 0)
        self.assertAlmostEqual(results['msms_count_gt3_percent'], 100 / 3)
        self.assertEqual(results['calibrated_mass_error_ppm_median'], 2)
        self.assertEqual(results['calibrated_mass_error_ppm_q25'], 1.5)
        self.assertEqual(results['uncalibrated_mass_error_ppm_q75'], 3.5)
        self.assertEqual(results['peptide_count'], 2)
        self.assertEqual(results['protein_group_count'], 2)
        self.assertAlmostEqual(results['charge_2_percent'], 100 / 3)
        self.assertAlmostEqual(results['charge_gt4_percent'], 100 / 3)
        self.assertEqual(results['max_retention_time_min'], 100)

    def test_empty_evidence_is_persistable(self):
        summary = self.summarize([])
        self.assertEqual(summary['status'], 'no_identifications')
        self.assertIsNone(summary['results']['charge_2_percent'])
        self.assertEqual(summary['results']['ids_over_relative_rt'], [])
        json.dumps(summary, allow_nan=False)

    def test_missing_files_and_columns(self):
        with self.assertRaisesRegex(FileNotFoundError, 'msmsScans.txt'):
            self.summarize([], files=module.REQUIRED_FILES[:-1])
        with tempfile.TemporaryDirectory() as directory:
            for name in module.REQUIRED_FILES:
                (Path(directory) / name).write_text('Sequence\tIntensity\n')
            with self.assertRaisesRegex(ValueError, 'Charge'):
                module.summarize(directory)

    def test_cli_writes_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in module.REQUIRED_FILES:
                (Path(directory) / name).write_text('')
            (Path(directory) / 'evidence.txt').write_text(evidence([{'Intensity': '1'}]))
            output = Path(directory) / 'hela_metrics.json'
            subprocess.run([sys.executable, str(SCRIPT), '--txt', directory,
                            '--rawfile', 'run.raw', '--summary', str(output)], check=True)
            summary = json.loads(output.read_text())
            self.assertEqual((summary['rawfile'], summary['qc_type']), ('run.raw', 'hela'))


if __name__ == '__main__':
    unittest.main()
