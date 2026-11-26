process SKYLINE_BSA {
    tag "${metadata.basename}"
    container params.skyline_container
    // Wine requires the image's root-owned prefix, so this task cannot run as the
    // service user. Write directly into the work directory (no scratch) where
    // docker.fixOwnership hands the root-owned files back after the task.
    containerOptions '--user root'
    scratch false
    cpus 2
    memory '8 GB'
    publishDir { "${params.outdir}/bsa/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(raw_file, stageAs: 'raw/*'), path(template_dir, stageAs: 'template')

    output:
    tuple val(metadata), path('skyline/peptides.tsv'), emit: report
    tuple val(metadata), path('skyline'), emit: artifacts

    script:
    def raw_arg = raw_file.toString().replace("'", "'\"'\"'")
    def report_name = params.bsa_report_name.toString().replace("'", "'\"'\"'")
    def document = params.bsa_document.toString().replace("'", "'\"'\"'")
    def report_template = params.bsa_report_template.toString().replace("'", "'\"'\"'")
    """
    mkdir -p skyline
    wine SkylineCmd \\
        --dir="\$PWD" \\
        --in='template/${document}' \\
        --out=skyline/bsa.sky \\
        --import-file='${raw_arg}' \\
        --report-add='template/${report_template}' \\
        --report-conflict-resolution=overwrite \\
        --report-name='${report_name}' \\
        --report-format=tsv --report-invariant \\
        --report-file=skyline/peptides.tsv \\
        > skyline/skyline.log 2>&1
    test -s skyline/peptides.tsv
    """
}

process SUMMARIZE_BSA {
    tag "${metadata.basename}"
    container params.bsa_summary_container
    // HOME is '/' in the uv image, so uv cannot create its cache when the task
    // runs as the service user. Point it at a writable location.
    containerOptions '--user $(id -u):$(id -g) --env UV_CACHE_DIR=/tmp/uv-cache'
    cpus 1
    memory '1 GB'
    publishDir { "${params.outdir}/bsa/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(report, stageAs: 'peptides.tsv')
    path summarizer

    output:
    tuple val(metadata), path('bsa_metrics.json'), path('bsa_peptide_metrics.tsv'), emit: metrics

    script:
    def basename = metadata.basename.replace("'", "'\"'\"'")
    """
    uv run --no-project python ${summarizer} --report peptides.tsv \\
        --rawfile '${basename}' \\
        --summary bsa_metrics.json --peptides bsa_peptide_metrics.tsv
    """
}

workflow BSA_QC {
    take:
    files

    main:
    SKYLINE_BSA(files)
    SUMMARIZE_BSA(SKYLINE_BSA.out.report, file("${projectDir}/bin/summarize_bsa.py", checkIfExists: true))

    emit:
    metrics = SUMMARIZE_BSA.out.metrics
    skyline = SKYLINE_BSA.out.artifacts
}
