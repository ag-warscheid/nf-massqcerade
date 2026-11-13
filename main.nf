#!/usr/bin/env nextflow

nextflow.enable.dsl = 2

// Optional directory levels below QC include files directly in QC.
params.raw_glob = '/mnt/rawdata/**/QC/bsa/*.raw'
params.allowed_qc_types = ['bsa', 'hela']

workflow {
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


    raw_files
        .toList()
        .view { discovered_files ->
            if (discovered_files.isEmpty()) {
                return 'No .raw files with an allowed QC processing type found.'
            }

            discovered_files
                .sort { a, b ->
                    (a.basename <=> b.basename) ?: (a.path.toString() <=> b.path.toString())
                }
                .collect { "${it.basename}\t${it.qc_type}" }
                .join('\n')
        }
}
