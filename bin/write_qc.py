#!/usr/bin/env python3
"""Write a completed BSA or HeLa QC summary to PostgreSQL (requires psycopg 3; run via uv)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


REQUIRED_ENV = ('PGHOST', 'PGPORT', 'PGDATABASE', 'PGUSER', 'PGPASSWORD',
                'PGSCHEMA', 'PGTABLE', 'PGRAWFILE_COLUMN')
BSA_STATUSES = ('ok', 'missing_peptides', 'no_detected_peptides')
HELA_STATUSES = ('ok', 'no_identifications')
# Recognized completion statuses and the JSON type of `results` per QC type.
QC_TYPES = {'bsa': (BSA_STATUSES, list), 'hela': (HELA_STATUSES, dict)}


def database_settings(environ):
    missing = [name for name in REQUIRED_ENV if not environ.get(name)]
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
    identifiers = tuple(environ[name] for name in ('PGSCHEMA', 'PGTABLE', 'PGRAWFILE_COLUMN'))
    if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name) for name in identifiers):
        raise ValueError('PGSCHEMA, PGTABLE and PGRAWFILE_COLUMN must be simple SQL identifiers')
    port = environ['PGPORT']
    if not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
        raise ValueError('PGPORT must be an integer between 1 and 65535')
    # libpq also honors optional PGSSLMODE, PGSSLROOTCERT, etc. from the environment.
    connection = dict(host=environ['PGHOST'], port=int(port), dbname=environ['PGDATABASE'],
                      user=environ['PGUSER'], password=environ['PGPASSWORD'], connect_timeout=30)
    return connection, identifiers


def load_summary(path, rawfile):
    with open(path, encoding='utf-8') as handle:
        summary = json.load(handle)
    if not isinstance(summary, dict):
        raise ValueError('Summary must be a JSON object')
    if not rawfile or summary.get('rawfile') != rawfile + '.raw':
        raise ValueError('Summary filename does not match the extensionless database rawfile')
    if summary.get('qc_type') not in QC_TYPES:
        raise ValueError(f"Summary QC type must be one of: {', '.join(QC_TYPES)}")
    statuses, results_type = QC_TYPES[summary['qc_type']]
    if summary.get('status') not in statuses:
        raise ValueError('Summary must contain a recognized completion status for its QC type')
    if not isinstance(summary.get('results'), results_type):
        raise ValueError(f"{summary['qc_type']} results must be a JSON "
                         f"{'array' if results_type is list else 'object'}")
    # Reject non-standard NaN/Infinity values accepted by Python's JSON decoder.
    json.dumps(summary, allow_nan=False)
    return summary


def skyline_provenance(document_path, report_template_path, result_document_path):
    """Return the runtime Skyline version and hashes of the analysis resources."""
    try:
        result_document = ET.parse(result_document_path).getroot()
    except ET.ParseError as error:
        raise ValueError('Skyline result document must be valid XML') from error
    version = result_document.attrib.get('software_version')
    if not version:
        raise ValueError('Skyline result document must declare software_version')
    return {
        'version': version,
        'document_sha256': hashlib.sha256(Path(document_path).read_bytes()).hexdigest(),
        'report_template_sha256': hashlib.sha256(Path(report_template_path).read_bytes()).hexdigest(),
    }


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def maxquant_provenance(mqpar_template_path, fasta_path, parameters_path):
    """Return the runtime MaxQuant version and hashes of the search resources."""
    version = None
    with open(parameters_path, encoding='utf-8-sig') as handle:
        for line in handle:
            name, _, value = line.rstrip('\r\n').partition('\t')
            if name == 'Version':
                version = value.strip()
                break
    if not version:
        raise ValueError('MaxQuant parameters.txt must declare Version')
    return {
        'version': version,
        'mqpar_template_sha256': sha256_file(mqpar_template_path),
        'fasta_sha256': sha256_file(fasta_path),
    }


def build_software(qc_type, software, args):
    """Complete the Nextflow-supplied provenance with runtime versions and hashes."""
    if not isinstance(software, dict):
        raise ValueError('Processing software must be a JSON object')
    if qc_type == 'bsa':
        if not isinstance(software.get('skyline'), dict):
            raise ValueError('Processing software must contain a Skyline JSON object')
        resources = (args.skyline_document, args.skyline_report_template, args.skyline_result_document)
        if not all(resources):
            raise ValueError('BSA write-back requires the --skyline-* arguments')
        software['skyline'].update(skyline_provenance(*resources))
    else:
        if not isinstance(software.get('maxquant'), dict):
            raise ValueError('Processing software must contain a MaxQuant JSON object')
        resources = (args.mqpar_template, args.fasta, args.maxquant_parameters)
        if not all(resources):
            raise ValueError('HeLa write-back requires --mqpar-template, --fasta and --maxquant-parameters')
        software['maxquant'].update(maxquant_provenance(*resources))
    software['summary'] = {
        'script': Path(args.summarizer).name,
        'sha256': hashlib.sha256(Path(args.summarizer).read_bytes()).hexdigest(),
        'container': software.pop('summary_container'),
    }
    json.dumps(software, allow_nan=False)
    return software


def write_summary(connection, identifiers, rawfile, summary, software):
    from psycopg import sql
    from psycopg.types.json import Json

    schema, table, column = identifiers
    target = sql.Identifier(schema, table)
    raw_column = sql.Identifier(column)
    # The supplied DDL has no unique key, so ON CONFLICT is not available.
    # Serialize update/insert transactions, including concurrent workflow invocations.
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '60s'")
            cursor.execute(sql.SQL('LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE').format(target))
            cursor.execute(sql.SQL('''
                UPDATE {} SET processing_software = %s, status = %s, results = %s
                WHERE {} = %s AND qc_type = %s
            ''').format(target, raw_column),
                           (Json(software), summary['status'], Json(summary['results']),
                            rawfile, summary['qc_type']))
            if cursor.rowcount:
                return 'updated'
            cursor.execute(sql.SQL('''
                INSERT INTO {} ({}, qc_type, processing_software, status, results)
                VALUES (%s, %s, %s, %s, %s)
            ''').format(target, raw_column),
                           (rawfile, summary['qc_type'], Json(software),
                            summary['status'], Json(summary['results'])))
            return 'inserted'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary', required=True)
    parser.add_argument('--rawfile', required=True, help='Extensionless database raw name')
    parser.add_argument('--processing-software', required=True, help='Software provenance as JSON')
    parser.add_argument('--summarizer', required=True, help='Summarizer source for SHA-256 provenance')
    parser.add_argument('--skyline-document', help='BSA: input .sky document for SHA-256 provenance')
    parser.add_argument('--skyline-report-template',
                        help='BSA: input .skyr report template for SHA-256 provenance')
    parser.add_argument('--skyline-result-document',
                        help='BSA: generated .sky document containing the runtime Skyline version')
    parser.add_argument('--mqpar-template', help='HeLa: input mqpar.xml template for SHA-256 provenance')
    parser.add_argument('--fasta', help='HeLa: search FASTA file for SHA-256 provenance')
    parser.add_argument('--maxquant-parameters',
                        help='HeLa: MaxQuant txt/parameters.txt containing the runtime MaxQuant version')
    parser.add_argument('--receipt', required=True)
    args = parser.parse_args()
    try:
        settings, identifiers = database_settings(os.environ)
        summary = load_summary(args.summary, args.rawfile)
        software = build_software(summary['qc_type'], json.loads(args.processing_software), args)
        import psycopg
        with psycopg.connect(**settings) as connection:
            action = write_summary(connection, identifiers, args.rawfile, summary, software)
        # Only produce an output after the transaction has committed.
        Path(args.receipt).write_text(json.dumps({
            'rawfile': args.rawfile, 'qc_type': summary['qc_type'], 'action': action,
        }, indent=2) + '\n', encoding='utf-8')
    except ImportError:
        print('QC write-back requires psycopg 3: run it with `uv run` from the project directory', file=sys.stderr)
        return 1
    except Exception as error:
        diag = getattr(error, 'diag', None)
        if diag is not None and type(error).__name__ == 'ForeignKeyViolation':
            # Constraint/table names are schema metadata, not user data.
            print(f'QC write-back failed: rawfile {args.rawfile!r} is not registered in the '
                  f'rawfiles table (constraint {diag.constraint_name!r} on '
                  f'{diag.schema_name}.{diag.table_name}).', file=sys.stderr)
            print('Check the rawfiles table: the name must exist there exactly '
                  '(extensionless) before QC results can be written. '
                  'No receipt was written.', file=sys.stderr)
            return 1
        # Database errors can include connection details or SQL values. Do not log them.
        print(f'QC write-back failed ({type(error).__name__}); no receipt was written. '
              'Check database access, the input summary and the foreign-key rawfile.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
