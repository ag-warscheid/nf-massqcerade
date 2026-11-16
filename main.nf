#!/usr/bin/env nextflow

nextflow.enable.dsl = 2

// Optional directory levels below QC include files directly in QC.
//params.raw_glob = '/mnt/rawdata/**/QC/{,**/}*.raw'
params.raw_glob = '/mnt/rawdata/QEplus/QC/{,**/}QEplus046*.raw'
params.allowed_qc_types = ['bsa', 'hela']

include { sqlQuery } from 'plugin/nf-sqldb'
params.run_bsa = true

params.bsa_template_dir = "${projectDir}/assets/bsa"
params.bsa_document = 'bsa-qc.sky'
params.bsa_report_template = 'bsa-qc.skyr'
params.bsa_report_name = 'BSA-QC'
params.skyline_container = 'proteowizard/pwiz-skyline-i-agree-to-the-vendor-licenses:latest'
params.bsa_summary_container = 'ghcr.io/astral-sh/uv:python3.12-bookworm'
params.outdir = "${launchDir}/results"

include { BSA_QC } from './modules/bsa_qc'
include { WRITE_QC } from './modules/write_qc'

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
        db: 'qc',
        query: "SELECT DISTINCT \"${column}\" AS rawfile FROM \"${schema}\".\"${table}\" WHERE \"${column}\" IS NOT NULL"
    ).collect { row -> row.rawfile }.toSet()

    unprocessed_files = raw_files
        .filter { metadata -> !processed_names.contains(metadata.path.baseName) }

    def run_bsa = params.run_bsa.toString().toLowerCase()
    if (!(run_bsa in ['true', 'false'])) {
        error 'run_bsa must be true or false.'
    }
    if (run_bsa == 'true') {
        bsa_inputs = unprocessed_files
            .filter { metadata -> metadata.qc_type == 'bsa' }
            .toList()
            .flatMap { records ->
                def duplicates = records.groupBy { it.path.baseName }
                    .findAll { name, files -> files.size() > 1 }.keySet()
                if (duplicates) {
                    error "Duplicate BSA raw names would overwrite results: ${duplicates.join(', ')}. Narrow raw_glob or run separately with different outdir values."
                }
                records
            }
            .map { metadata ->
                def template_dir = file(params.bsa_template_dir, checkIfExists: true)
                [params.bsa_document, params.bsa_report_template].each { name ->
                    if (name.toString().contains('/') || name.toString().contains('\\')) {
                        error 'bsa_document and bsa_report_template must be filenames inside bsa_template_dir.'
                    }
                    def resource = template_dir.resolve(name)
                    if (!java.nio.file.Files.isRegularFile(resource) ||
                        resource.text.contains('DUMMY_BSA_RESOURCE')) {
                        error "Replace the placeholder with a real Skyline resource: ${resource}"
                    }
                }
                tuple(metadata + [run_id: metadata.path.baseName], metadata.path, template_dir)
            }
        BSA_QC(bsa_inputs)
        qc_write_inputs = BSA_QC.out.metrics.join(BSA_QC.out.skyline)
        WRITE_QC(
            qc_write_inputs,
            file("${projectDir}/bin/write_qc.py", checkIfExists: true),
            file("${projectDir}/bin/summarize_bsa.py", checkIfExists: true),
            file("${params.bsa_template_dir}/${params.bsa_document}", checkIfExists: true),
            file("${params.bsa_template_dir}/${params.bsa_report_template}", checkIfExists: true)
        )
    }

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
