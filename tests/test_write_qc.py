import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

spec = importlib.util.spec_from_file_location('write_qc', Path(__file__).resolve().parents[1] / 'bin/write_qc.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

ENV = dict(PGHOST='localhost', PGPORT='5432', PGDATABASE='qc', PGUSER='qc',
           PGPASSWORD='secret', PGSCHEMA='mslab', PGTABLE='qc', PGRAWFILE_COLUMN='rawfile')
SUMMARY = dict(rawfile='run.raw', qc_type='bsa', status='ok', results=[{'peptide': 'AAA'}])
HELA_SUMMARY = dict(rawfile='run.raw', qc_type='hela', status='ok', results={'peptide_count': 10})
try:
    import psycopg
except ImportError:
    psycopg = None


class ValidationTests(unittest.TestCase):
    def load(self, summary, rawfile='run'):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'summary.json'
            path.write_text(json.dumps(summary))
            return module.load_summary(path, rawfile)

    def test_database_settings(self):
        settings, identifiers = module.database_settings(ENV)
        self.assertEqual(identifiers, ('mslab', 'qc', 'rawfile'))
        self.assertEqual(settings['dbname'], 'qc')
        self.assertEqual(settings['port'], 5432)

    def test_missing_settings(self):
        with self.assertRaisesRegex(ValueError, 'PGPASSWORD'):
            module.database_settings({**ENV, 'PGPASSWORD': ''})

    def test_invalid_identifiers_and_ports(self):
        for name in ('PGSCHEMA', 'PGTABLE', 'PGRAWFILE_COLUMN'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                module.database_settings({**ENV, name: 'qc; DROP TABLE qc'})
        for port in ('0', '65536', '-1', 'abc'):
            with self.subTest(port=port), self.assertRaises(ValueError):
                module.database_settings({**ENV, 'PGPORT': port})

    def test_skyline_provenance_includes_runtime_version_and_input_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            document = Path(directory) / 'bsa-qc.sky'
            report_template = Path(directory) / 'bsa-qc.skyr'
            result_document = Path(directory) / 'bsa.sky'
            document_bytes = (b'<?xml version="1.0"?>'
                              b'<srm_settings software_version="Skyline 26.1"/>')
            report_bytes = b'<views><view name="BSA-QC"/></views>\n'
            document.write_bytes(document_bytes)
            report_template.write_bytes(report_bytes)
            result_document.write_text(
                '<srm_settings software_version="Skyline-daily 26.11"/>', encoding='utf-8')

            provenance = module.skyline_provenance(document, report_template, result_document)

            self.assertEqual(provenance, {
                'version': 'Skyline-daily 26.11',
                'document_sha256': hashlib.sha256(document_bytes).hexdigest(),
                'report_template_sha256': hashlib.sha256(report_bytes).hexdigest(),
            })

    def test_skyline_provenance_requires_runtime_version(self):
        with tempfile.TemporaryDirectory() as directory:
            document = Path(directory) / 'bsa-qc.sky'
            report_template = Path(directory) / 'bsa-qc.skyr'
            result_document = Path(directory) / 'bsa.sky'
            result_document.write_text('<srm_settings/>', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'software_version'):
                module.skyline_provenance(document, report_template, result_document)

    def test_maxquant_provenance_includes_runtime_version_and_input_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            mqpar = Path(directory) / 'mqpar.xml'
            fasta = Path(directory) / 'human.fasta'
            parameters = Path(directory) / 'parameters.txt'
            mqpar.write_bytes(b'<MaxQuantParams/>')
            fasta.write_bytes(b'>sp|P1|A\nMAAA\n')
            parameters.write_text('Parameter\tValue\nVersion\t2.7.5.0\n', encoding='utf-8')

            provenance = module.maxquant_provenance(mqpar, fasta, parameters)

            self.assertEqual(provenance, {
                'version': '2.7.5.0',
                'mqpar_template_sha256': hashlib.sha256(b'<MaxQuantParams/>').hexdigest(),
                'fasta_sha256': hashlib.sha256(b'>sp|P1|A\nMAAA\n').hexdigest(),
            })

    def test_maxquant_provenance_requires_runtime_version(self):
        with tempfile.TemporaryDirectory() as directory:
            parameters = Path(directory) / 'parameters.txt'
            parameters.write_text('Parameter\tValue\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Version'):
                module.maxquant_provenance(parameters, parameters, parameters)

    def test_all_completed_statuses_are_persistable(self):
        for status in module.BSA_STATUSES:
            summary = {**SUMMARY, 'status': status}
            self.assertEqual(self.load(summary), summary)
        for status in module.HELA_STATUSES:
            summary = {**HELA_SUMMARY, 'status': status}
            self.assertEqual(self.load(summary), summary)

    def test_filename_normalization_preserves_dots_and_quotes(self):
        self.assertEqual(self.load({**SUMMARY, 'rawfile': "run.a'b.raw"}, "run.a'b")['rawfile'],
                         "run.a'b.raw")

    def test_invalid_summary(self):
        for summary in ([], {**SUMMARY, 'rawfile': 'other.raw'},
                        {**SUMMARY, 'qc_type': 'hela'}, {**SUMMARY, 'qc_type': 'other'},
                        {**SUMMARY, 'status': 'running'}, {**SUMMARY, 'results': {}},
                        {**SUMMARY, 'results': [float('nan')]}, {**HELA_SUMMARY, 'results': []},
                        {**HELA_SUMMARY, 'status': 'missing_peptides'}):
            with self.subTest(summary=summary), self.assertRaises(ValueError):
                self.load(summary)


@unittest.skipUnless(psycopg, 'Run with `uv run` to install psycopg for SQL write-back tests')
class WriteTests(unittest.TestCase):
    def connection(self, rowcount):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.rowcount = rowcount
        return connection, cursor

    def test_insert_uses_parameters_and_json_adapters(self):
        connection, cursor = self.connection(0)
        rawfile = "run'; DROP TABLE qc; --"
        action = module.write_summary(connection, ('mslab', 'qc', 'rawfile'), rawfile,
                                      SUMMARY, {'skyline': {'container': 'image'}})
        self.assertEqual(action, 'inserted')
        calls = cursor.execute.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertIn('LOCK TABLE "mslab"."qc" IN SHARE ROW EXCLUSIVE MODE',
                      calls[1].args[0].as_string())
        query, values = calls[-1].args
        self.assertIn('INSERT INTO "mslab"."qc" ("rawfile", qc_type,', query.as_string())
        self.assertNotIn(rawfile, query.as_string())
        self.assertEqual(values[0:2], (rawfile, 'bsa'))
        self.assertEqual(values[2].obj, {'skyline': {'container': 'image'}})
        self.assertEqual(values[3], 'ok')
        self.assertEqual(values[4].obj, SUMMARY['results'])
        connection.transaction.assert_called_once()

    def test_existing_rows_are_updated_without_insert(self):
        connection, cursor = self.connection(1)
        self.assertEqual(module.write_summary(connection, ('mslab', 'qc', 'rawfile'),
                                             'run', SUMMARY, {}), 'updated')
        self.assertEqual(cursor.execute.call_count, 3)
        query, values = cursor.execute.call_args.args
        self.assertIn('WHERE "rawfile" = %s AND qc_type = %s', query.as_string())
        self.assertEqual(values[-2:], ('run', 'bsa'))

    def test_database_failure_exits_transaction_with_error(self):
        connection, cursor = self.connection(0)
        cursor.execute.side_effect = [None, None, None, RuntimeError('foreign key')]
        with self.assertRaisesRegex(RuntimeError, 'foreign key'):
            module.write_summary(connection, ('mslab', 'qc', 'rawfile'), 'run', SUMMARY, {})
        exit_args = connection.transaction.return_value.__exit__.call_args.args
        self.assertIs(exit_args[0], RuntimeError)


if __name__ == '__main__':
    unittest.main()
