import importlib.util
from pathlib import Path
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
            'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
            'AAA\t3\t12\t50\t25\t0.4\t11\t13\n'
            'BBB\t2\t20\t200\t100\t0.4\t19\t22\n'
            'CCC\t2\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\t#N/A\n')
        self.assertEqual(summary['target_peptides'], 3)
        self.assertEqual(summary['detected_peptides'], 2)
        self.assertEqual(summary['peptides'], peptides)
        self.assertEqual(peptides[0]['retention_time_min'], 11)
        self.assertEqual(peptides[1]['retention_time_min'], 20)
        self.assertEqual(peptides[0]['intensity_area'], 150)
        self.assertEqual(peptides[1]['intensity_area'], 200)
        self.assertFalse(any(key.startswith('median_') for key in summary))
        self.assertNotIn('source_path', summary)
        self.assertNotIn('peak_shape_definition', summary)
        self.assertIsNone(peptides[-1]['intensity_area'])

    def test_empty_report_has_no_fabricated_values(self):
        summary, peptides = self.summarize('')
        self.assertEqual(summary['status'], 'no_detected_peptides')
        self.assertEqual(summary['peptides'], [])
        self.assertEqual(peptides, [])

    def test_peak_height_is_optional(self):
        headers = '\t'.join(c for c in module.REQUIRED if c != 'MaxHeight') + '\n'
        summary, _ = self.summarize('AAA\t2\t10\t100\t0.2\t9\t11\n', headers=headers)
        self.assertEqual(summary['peptides'][0]['intensity_area'], 100)
        self.assertIsNone(summary['peptides'][0]['peak_height'])

    def test_duplicate_precursors_fail(self):
        row = 'AAA\t2\t10\t100\t50\t0.2\t9\t11\n'
        with self.assertRaisesRegex(ValueError, 'Duplicate precursor'):
            self.summarize(row + row)

    def test_missing_columns_fail(self):
        with self.assertRaisesRegex(ValueError, 'missing columns'):
            self.summarize('', headers='PeptideSequence\n')

    def test_invalid_peak_bounds_produce_missing_shape(self):
        summary, _ = self.summarize('AAA\t2\t10\t100\t50\t0.2\t10\t11\n')
        self.assertIsNone(summary['peptides'][0]['boundary_asymmetry'])


if __name__ == '__main__':
    unittest.main()
