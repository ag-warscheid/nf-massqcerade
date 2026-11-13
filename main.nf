#!/usr/bin/env nextflow

nextflow.enable.dsl = 2

// Optional directory levels below QC include files directly in QC.
//params.raw_glob = '/mnt/rawdata/**/QC/{,**/}*.raw'
params.raw_glob = '/mnt/rawdata/**/QC/{,**/}QEplus044148.raw'
params.allowed_qc_types = ['bsa', 'hela']

include { sqlQuery } from 'plugin/nf-sqldb'

workflow {
    // Fail without logging credentials if the environment file was not loaded.
    ['PGHOST', 'PGPORT', 'PGDATABASE', 'PGUSER', 'PGPASSWORD',
     'PGSCHEMA', 'PGTABLE', 'PGRAWFILE_COLUMN'].each { name ->
        if (!System.getenv(name)) {
            error "Missing required environment variable: ${name}. Load your database .conf file first."
        }
    }
    def port = System.getenv('PGPORT')
    if (!(port ==~ /[0-9]{1,5}/) || port.toInteger() < 1 || port.toInteger() > 65535) {
        error 'PGPORT must be an integer between 1 and 65535.'
    }
    // SQL identifiers cannot use bind parameters: validate and quote them instead.
    def schema = System.getenv('PGSCHEMA')
    def table = System.getenv('PGTABLE')
    def column = System.getenv('PGRAWFILE_COLUMN')
    [schema, table, column].each { identifier ->
        if (!(identifier ==~ /[A-Za-z_][A-Za-z0-9_]*/)) {
            error 'PGSCHEMA, PGTABLE and PGRAWFILE_COLUMN must be simple SQL identifiers.'
        }
    }

    if (!(params.allowed_qc_types instanceof List) ||
        params.allowed_qc_types.any { !(it instanceof String) || it.isEmpty() }) {
        error 'allowed_qc_types must be a list of non-empty strings (use a params JSON file).'
    }

    raw_files = Channel
        .fromPath(params.raw_glob, type: 'file', checkIfExists: false)
        .map { raw_file ->
            // The immediate parent folder selects the future QC processing type.
            // Keep the full path for future database filtering and processing.
            [basename: raw_file.name, qc_type: raw_file.parent.name, path: raw_file]
        }
        .filter { metadata -> metadata.qc_type in params.allowed_qc_types }

    // Execute exactly once in the workflow, outside per-file channel operators.
    // This is not a cached task: even -resume reads a fresh database snapshot.
    processed_names = sqlQuery(
        db: "${table}",
        query: "SELECT DISTINCT \"${column}\" AS rawfile FROM \"${schema}\".\"${table}\" WHERE \"${column}\" IS NOT NULL"
    ).collect { row -> row.rawfile }.toSet()

    unprocessed_files = raw_files
        .filter { metadata -> !processed_names.contains(metadata.path.baseName) }

    unprocessed_files
        .toList()
        .view { discovered_files ->
            if (discovered_files.isEmpty()) {
                return 'No unprocessed .raw files with an allowed QC processing type found.'
            }

            discovered_files
                .sort { a, b ->
                    (a.basename <=> b.basename) ?: (a.path.toString() <=> b.path.toString())
                }
                .collect { "${it.basename}\t${it.qc_type}" }
                .join('\n')
        }
}
