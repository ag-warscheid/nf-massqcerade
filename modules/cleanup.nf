// Describe the outputs of one task for CLEANUP_WORKDIRS: the task directory they
// live in and where publishDir copies them (the same path relative to publish_dir).
def cleanupTarget(workDir, List outputs, String publishDir) {
    def work = workDir.toAbsolutePath().normalize()
    def first = outputs[0].toAbsolutePath().normalize()
    // Task directories are <work>/<2 hex>/<30 hex>; outputs live below them.
    if (!first.startsWith(work) || work.relativize(first).nameCount < 3) {
        error "Output ${first} is not inside a task directory of ${work}; refusing to plan its cleanup."
    }
    def parts = work.relativize(first)
    def task = work.resolve(parts.getName(0).toString()).resolve(parts.getName(1).toString())
    def relative = outputs.collect { output ->
        def path = output.toAbsolutePath().normalize()
        if (!path.startsWith(task)) {
            error "Outputs ${first} and ${path} come from different tasks."
        }
        task.relativize(path).toString()
    }
    return [task_dir: task.toString(), publish_dir: publishDir, outputs: relative]
}

def cleanupTargets(workDir, List tasks, String publishDir) {
    return groovy.json.JsonOutput.toJson(tasks.collect { outputs -> cleanupTarget(workDir, outputs, publishDir) })
}

process CLEANUP_WORKDIRS {
    tag "${metadata.basename}"
    // Run on the Nextflow host: the task directories belong to other tasks and
    // are addressed by absolute path.
    container null
    cache false
    scratch false
    // A failed cleanup must not fail the QC run; the task directories are kept.
    errorStrategy 'ignore'
    cpus 1
    memory '512 MB'

    input:
    tuple val(metadata), path(receipt, stageAs: 'qc_writeback.json'), val(targets)
    path cleaner

    script:
    def targets_arg = targets.replace("'", "'\"'\"'")
    """
    uv run --no-project python ${cleaner} --work-dir '${workflow.workDir}' \\
        --receipt qc_writeback.json --targets '${targets_arg}'
    """
}
