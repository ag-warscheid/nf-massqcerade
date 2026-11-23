#!/usr/bin/env nextflow

include { sqlQuery } from 'plugin/nf-sqldb'
include { BSA_QC } from './modules/bsa_qc'
include { WRITE_BSA_QC } from './modules/write_qc'
include { WRITE_HELA_QC } from './modules/write_qc'
include { HELA_QC } from './modules/hela_qc'
include { CLEANUP_WORKDIRS as CLEANUP_BSA_WORKDIRS; cleanupTargets } from './modules/cleanup'
include { CLEANUP_WORKDIRS as CLEANUP_HELA_WORKDIRS } from './modules/cleanup'

// Fail without logging credentials if the environment file was not loaded.
def validateDatabaseEnv() {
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
    return [schema: schema, table: table, column: column]
}

def validateAllowedQcTypes() {
    if (!(params.allowed_qc_types instanceof List) ||
        params.allowed_qc_types.any { type -> !(type instanceof String) || type.isEmpty() }) {
        error 'allowed_qc_types must be a list of non-empty strings (use a params JSON file).'
    }
}

// Params files and the command line may supply booleans as strings.
def flagEnabled(name) {
    def value = params[name].toString().toLowerCase()
    if (!(value in ['true', 'false'])) {
        error "${name} must be true or false."
    }
    return value == 'true'
}

def failOnDuplicateNames(records, label) {
    def duplicates = records.groupBy { metadata -> metadata.path.baseName }
        .findAll { _name, files -> files.size() > 1 }.keySet()
    if (duplicates) {
        error "Duplicate ${label} raw names would overwrite results: ${duplicates.join(', ')}. Narrow raw_glob or run separately with different outdir values."
    }
    return records
}

workflow {
    def identifiers = validateDatabaseEnv()
    validateAllowedQcTypes()
    def runBsa = flagEnabled('run_bsa')
    def runHela = flagEnabled('run_hela')
    def cleanupWorkdirs = flagEnabled('cleanup_workdirs')
    def cleaner = file("${projectDir}/bin/cleanup_workdirs.py", checkIfExists: true)

    raw_files = channel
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
        query: "SELECT DISTINCT \"${identifiers.column}\" AS rawfile FROM \"${identifiers.schema}\".\"${identifiers.table}\" WHERE \"${identifiers.column}\" IS NOT NULL"
    ).collect { row -> row.rawfile }.toSet()

    unprocessed_files = raw_files
        .filter { metadata -> !processed_names.contains(metadata.path.baseName) }

    if (runBsa) {
        bsa_inputs = unprocessed_files
            .filter { metadata -> metadata.qc_type == 'bsa' }
            .toList()
            .flatMap { records -> failOnDuplicateNames(records, 'BSA') }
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

        WRITE_BSA_QC(
            BSA_QC.out.metrics.join(BSA_QC.out.skyline),
            file("${projectDir}/bin/write_qc.py", checkIfExists: true),
            file("${projectDir}/bin/summarize_bsa.py", checkIfExists: true),
            file("${params.bsa_template_dir}/${params.bsa_document}", checkIfExists: true),
            file("${params.bsa_template_dir}/${params.bsa_report_template}", checkIfExists: true)
        )

        if (cleanupWorkdirs) {
            // Only samples whose results were committed to the database (receipt)
            // lose their task directories; failed samples stay resumable.
            CLEANUP_BSA_WORKDIRS(
                WRITE_BSA_QC.out.receipt
                    .join(BSA_QC.out.skyline)
                    .join(BSA_QC.out.metrics)
                    .map { metadata, receipt, skyline, summary, peptides ->
                        tuple(metadata, receipt, cleanupTargets(
                            workflow.workDir, [[skyline], [summary, peptides]],
                            "${params.outdir}/bsa/${metadata.run_id}".toString()))
                    },
                cleaner
            )
        }
    }

    if (runHela) {
        hela_inputs = unprocessed_files
            .filter { metadata -> metadata.qc_type == 'hela' }
            .toList()
            .flatMap { records -> failOnDuplicateNames(records, 'HeLa') }
            .map { metadata ->
                if (!params.hela_fasta) {
                    error 'hela_fasta must be set to the protein FASTA file used by the MaxQuant search.'
                }
                def fasta = file(params.hela_fasta, checkIfExists: true)
                def mqpar = file(params.hela_mqpar, checkIfExists: true)
                tuple(metadata + [run_id: metadata.path.baseName], metadata.path, fasta, mqpar)
            }

        HELA_QC(hela_inputs)

        WRITE_HELA_QC(
            HELA_QC.out.metrics.join(hela_inputs.map { metadata, _raw, fasta, mqpar -> tuple(metadata, fasta, mqpar) }),
            file("${projectDir}/bin/write_qc.py", checkIfExists: true),
            file("${projectDir}/bin/maxquant_extract_metrics.py", checkIfExists: true)
        )

        if (cleanupWorkdirs) {
            CLEANUP_HELA_WORKDIRS(
                WRITE_HELA_QC.out.receipt
                    .join(HELA_QC.out.metrics)
                    .join(HELA_QC.out.artifacts)
                    .map { metadata, receipt, summary, txt, mqpar, log ->
                        tuple(metadata, receipt, cleanupTargets(
                            workflow.workDir, [[summary], [txt, mqpar, log]],
                            "${params.outdir}/hela/${metadata.run_id}".toString()))
                    },
                cleaner
            )
        }
    }

    unprocessed_files
        .toList()
        .filter { discovered_files -> discovered_files.isEmpty() }
        .view { 'No unprocessed .raw files with an allowed QC processing type found.' }
}
