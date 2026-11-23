process WRITE_BSA_QC {
    tag "${metadata.basename}"
    // Run on the Nextflow host: inherit PG* without embedding credentials in
    // generated task scripts, command-line arguments or container configuration.
    container null
    cache false
    scratch false
    // Symlink instead of the global 'copy': the inputs are read in place on the host.
    stageInMode 'symlink'
    cpus 1
    memory '512 MB'
    publishDir { "${params.outdir}/bsa/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(summary, stageAs: 'bsa_metrics.json'), path(peptides), path(skyline_artifacts)
    path writer
    path summarizer
    path skyline_document
    path skyline_report_template

    output:
    tuple val(metadata), path('qc_writeback.json'), emit: receipt

    script:
    def rawfile = metadata.run_id.replace("'", "'\"'\"'")
    def software = groovy.json.JsonOutput.toJson([
        skyline: [container: params.skyline_container,
                  document: params.bsa_document,
                  report_template: params.bsa_report_template,
                  report_name: params.bsa_report_name],
        summary_container: params.bsa_summary_container
    ]).replace("'", "'\"'\"'")
    """
    uv run --project '${projectDir}' python ${writer} --summary bsa_metrics.json --rawfile '${rawfile}' \\
        --processing-software '${software}' --summarizer ${summarizer} \\
        --skyline-document ${skyline_document} \\
        --skyline-report-template ${skyline_report_template} \\
        --skyline-result-document ${skyline_artifacts}/bsa.sky \\
        --receipt qc_writeback.json
    """
}

process WRITE_HELA_QC {
    tag "${metadata.basename}"
    // Run on the Nextflow host, as WRITE_BSA_QC, so credentials stay in the environment.
    container null
    cache false
    scratch false
    // Symlink instead of the global 'copy': the inputs are read in place on the host.
    stageInMode 'symlink'
    cpus 1
    memory '512 MB'
    publishDir { "${params.outdir}/hela/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(summary, stageAs: 'hela_metrics.json'), path(txt, stageAs: 'txt'), path(fasta, stageAs: 'fasta/*'), path(mqpar_template, stageAs: 'template/mqpar.xml')
    path writer
    path extractor

    output:
    tuple val(metadata), path('qc_writeback.json'), emit: receipt

    script:
    def rawfile = metadata.run_id.replace("'", "'\"'\"'")
    def software = groovy.json.JsonOutput.toJson([
        maxquant: [container: params.maxquant_container,
                   mqpar_template: file(params.hela_mqpar).name,
                   fasta: file(params.hela_fasta).name],
        summary_container: params.hela_metrics_container
    ]).replace("'", "'\"'\"'")
    def fasta_arg = fasta.toString().replace("'", "'\"'\"'")
    """
    uv run --project '${projectDir}' python ${writer} --summary hela_metrics.json --rawfile '${rawfile}' \\
        --processing-software '${software}' --summarizer ${extractor} \\
        --mqpar-template template/mqpar.xml \\
        --fasta '${fasta_arg}' \\
        --maxquant-parameters txt/parameters.txt \\
        --receipt qc_writeback.json
    """
}
