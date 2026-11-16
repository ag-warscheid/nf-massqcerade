process WRITE_QC {
    tag "${metadata.basename}"
    // Run on the Nextflow host: inherit PG* without embedding credentials in
    // generated task scripts, command-line arguments or container configuration.
    container null
    cache false
    scratch false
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
