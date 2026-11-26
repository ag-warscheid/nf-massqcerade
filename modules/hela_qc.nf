process MAXQUANT_HELA {
    tag "${metadata.basename}"
    container params.maxquant_container
    // The image entrypoint prepends dotnet and a relative MaxQuantCmd.dll path,
    // which breaks Nextflow's task wrapper; MaxQuantCmd is invoked explicitly.
    // Keep the global --user option: this process overrides containerOptions, and
    // root-owned scratch files cannot be removed by the Nextflow user afterwards.
    containerOptions '--entrypoint "" --user $(id -u):$(id -g)'
    cpus 2
    memory '8 GB'
    publishDir { "${params.outdir}/hela/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(raw_file, stageAs: 'raw/*'), path(fasta, stageAs: 'fasta/*'), path(mqpar_template, stageAs: 'template/mqpar.xml')

    output:
    tuple val(metadata), path('maxquant/txt'), emit: txt
    tuple val(metadata), path('maxquant/mqpar.xml'), path('maxquant/maxquant.log'), emit: artifacts

    script:
    def raw_arg = raw_file.toString().replace("'", "'\"'\"'")
    def fasta_arg = fasta.toString().replace("'", "'\"'\"'")
    """
    mkdir -p maxquant
    cp template/mqpar.xml maxquant/mqpar.xml
    mq() { "\$(ls -d /opt/dotnet/dotnet*/ | head -n1)dotnet" /opt/maxquant/bin/MaxQuantCmd.dll "\$@" < /dev/null; }

    raw_path="\$PWD/"'${raw_arg}'
    fasta_path="\$PWD/"'${fasta_arg}'
    test -f "\$raw_path"
    test -f "\$fasta_path"

    # MaxQuantCmd accepts a single --changeParameter per call.
    mq maxquant/mqpar.xml -x filePaths "\$raw_path"
    mq maxquant/mqpar.xml -x fastaFilePath "\$fasta_path"
    mq maxquant/mqpar.xml -x numThreads ${task.cpus}
    # --changeParameter writes filePaths as plain text, which MaxQuant reads as
    # an empty list; restore the <string> element.
    sed -i 's#<filePaths>\\([^<]*\\)</filePaths>#<filePaths><string>\\1</string></filePaths>#' maxquant/mqpar.xml

    grep -qF "<filePaths><string>\$raw_path</string></filePaths>" maxquant/mqpar.xml
    grep -qF "<fastaFilePath>\$fasta_path</fastaFilePath>" maxquant/mqpar.xml

    # MaxQuant 2.7.5 ignores fixedCombinedFolder and writes combined/ next to
    # the raw file. Failed jobs leave *.error.txt in combined/proc but MaxQuantCmd
    # still exits 0. Scratch is discarded on failure, so surface the errors.
    combined="\$(dirname "\$raw_path")/combined"
    mq maxquant/mqpar.xml > maxquant/maxquant.log 2>&1 || { tail -n 50 maxquant/maxquant.log >&2; exit 1; }
    if ls "\$combined"/proc/*.error.txt > /dev/null 2>&1; then
        cat "\$combined"/proc/*.error.txt >&2
        exit 1
    fi
    mv "\$combined/txt" maxquant/txt
    test -s maxquant/txt/proteinGroups.txt
    """
}

process EXTRACT_HELA_METRICS {
    tag "${metadata.basename}"
    container params.hela_metrics_container
    // HOME is '/' in the uv image, so uv cannot create its cache when the task
    // runs as the service user. Point it at a writable location.
    containerOptions '--user $(id -u):$(id -g) --env UV_CACHE_DIR=/tmp/uv-cache'
    cpus 1
    memory '2 GB'
    publishDir { "${params.outdir}/hela/${metadata.run_id}" }, mode: 'copy'

    input:
    tuple val(metadata), path(txt, stageAs: 'txt')
    path extractor

    output:
    tuple val(metadata), path('hela_metrics.json'), emit: metrics

    script:
    def basename = metadata.basename.replace("'", "'\"'\"'")
    """
    uv run --no-project python ${extractor} --txt txt \\
        --rawfile '${basename}' --summary hela_metrics.json
    """
}

workflow HELA_QC {
    take:
    files

    main:
    MAXQUANT_HELA(files)
    EXTRACT_HELA_METRICS(MAXQUANT_HELA.out.txt,
                         file("${projectDir}/bin/maxquant_extract_metrics.py", checkIfExists: true))

    emit:
    metrics = EXTRACT_HELA_METRICS.out.metrics.join(MAXQUANT_HELA.out.txt)
    txt = MAXQUANT_HELA.out.txt
    artifacts = MAXQUANT_HELA.out.artifacts
}
