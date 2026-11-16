import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('summarize_bsa', Path(__file__).resolve().parents[1] / 'bin/summarize_bsa.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

HEADERS = '\t'.join(module.REQUIRED) + '\n'


class SummaryTests(unittest.TestCase):
    def summarize(self, rows, headers=HEADERS):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'report.tsv'
            report.write_text(headers + rows)
            return module.summarize(report)

    def test_multiple_charge_states_and_missing_peptides(self):
        summary, peptides = self.summarize(
            'AAA\t3\t12\t50\t25\t0.4\t11\t14\n'
            'BBB\t2\t20\t200\t100\t0.4\t19\t22\n'
            'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
            'AAA\t4\t15\t0\t10\t0.5\t14\t16\n'
            'CCC\t2\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\n')
        self.assertEqual(summary['status'], 'missing_peptides')
        self.assertEqual(set(summary), {'qc_type', 'status', 'results'})
        self.assertEqual(summary['results'], peptides)
        self.assertEqual([(p['peptide'], p['precursor_charge']) for p in peptides],
                         [('AAA', '2'), ('AAA', '3'), ('AAA', '4'), ('BBB', '2'), ('CCC', '2')])
        self.assertEqual(peptides[0], {
            'peptide': 'AAA', 'precursor_charge': '2', 'detected': True,
            'retention_time_min': 10, 'intensity_area': 100, 'peak_height': 50,
            'peak_width_fwhm_min': 0.2, 'boundary_asymmetry': 1,
        })
        self.assertEqual(peptides[1], {
            'peptide': 'AAA', 'precursor_charge': '3', 'detected': True,
            'retention_time_min': 12, 'intensity_area': 50, 'peak_height': 25,
            'peak_width_fwhm_min': 0.4, 'boundary_asymmetry': 2,
        })
        self.assertFalse(peptides[2]['detected'])
        for field in ('retention_time_min', 'intensity_area', 'peak_height',
                      'peak_width_fwhm_min', 'boundary_asymmetry'):
            self.assertIsNone(peptides[2][field])
            self.assertIsNone(peptides[-1][field])
        self.assertFalse(any(key.startswith('median_') for key in summary))
        self.assertNotIn('source_path', summary)
        self.assertNotIn('peak_shape_definition', summary)

    def test_all_peptides_detected_with_missing_charge_state(self):
        summary, _ = self.summarize(
            'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
            'AAA\t3\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\n'
            'BBB\t2\t20\t200\t100\t0.4\t19\t22\n')
        self.assertEqual(summary['status'], 'ok')

    def test_empty_report_has_no_fabricated_values(self):
        summary, peptides = self.summarize('')
        self.assertEqual(summary['status'], 'no_detected_peptides')
        self.assertEqual(summary['results'], [])
        self.assertEqual(peptides, [])

    def test_undetected_rows_are_retained(self):
        summary, peptides = self.summarize(
            'AAA\t2\t-1\t100\t50\t0.2\t0\t1\n'
            'AAA\t3\t10\t0\t50\t0.2\t9\t11\n')
        self.assertEqual(summary['status'], 'no_detected_peptides')
        self.assertEqual(len(peptides), 2)
        self.assertTrue(all(not peptide['detected'] for peptide in peptides))
        self.assertTrue(all(peptide['intensity_area'] is None for peptide in peptides))

    def test_peak_height_column_is_required_but_value_can_be_missing(self):
        headers = '\t'.join(c for c in module.REQUIRED if c != 'MaxHeight') + '\n'
        with self.assertRaisesRegex(ValueError, 'missing columns: MaxHeight'):
            self.summarize('', headers=headers)
        summary, _ = self.summarize('AAA\t2\t10\t100\t#N/A\t0.2\t9\t11\n')
        self.assertEqual(summary['results'][0]['intensity_area'], 100)
        self.assertIsNone(summary['results'][0]['peak_height'])

    def test_duplicate_precursors_fail(self):
        row = 'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
        with self.assertRaisesRegex(ValueError, 'Duplicate precursor'):
            self.summarize(row + row)

    def test_missing_columns_fail(self):
        with self.assertRaisesRegex(ValueError, 'missing columns'):
            self.summarize('', headers='PeptideSequence\n')

    def test_invalid_peak_bounds_produce_missing_shape(self):
        summary, _ = self.summarize('AAA\t2\t10\t100\t50\t0.2\t10\t11\n')
        self.assertIsNone(summary['results'][0]['boundary_asymmetry'])

    def test_cli_writes_precursor_rows_to_json_and_tsv(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'report.tsv'
            summary = Path(directory) / 'summary.json'
            peptides = Path(directory) / 'peptides.tsv'
            report.write_text(HEADERS +
                              'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
                              'AAA\t3\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\n')
            subprocess.run([sys.executable, module.__file__, '--report', str(report),
                            '--rawfile', 'run.raw', '--summary', str(summary),
                            '--peptides', str(peptides)], check=True)
            data = json.loads(summary.read_text())
            with peptides.open(newline='') as handle:
                rows = list(csv.DictReader(handle, delimiter='\t'))
            self.assertEqual(data['rawfile'], 'run.raw')
            self.assertEqual(set(data), {'rawfile', 'qc_type', 'status', 'results'})
            self.assertEqual(data['status'], 'ok')
            self.assertEqual(len(data['results']), 2)
            self.assertEqual([result['detected'] for result in data['results']], [True, False])
            self.assertEqual([(row['peptide'], row['precursor_charge']) for row in rows],
                             [('AAA', '2'), ('AAA', '3')])
            self.assertEqual(rows[0]['intensity_area'], '100.0')
            self.assertEqual(rows[1]['intensity_area'], '')
            self.assertEqual([row['detected'] for row in rows], ['True', 'False'])


if __name__ == '__main__':
    unittest.main()
