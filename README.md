# nf-massQCerade

A Nextflow DSL2 pipeline for mass-spec QC run discovery and per-file preparation.
It lists allowed raw-file basenames and their immediate parent folders (QC
processing types), then stages each accepted file in scratch for a preparation
task. Database filtering and mass-spec analysis are not yet implemented.

## Run

Install Nextflow and its supported Java runtime, then run from this directory:

```bash
nextflow run main.nf
```

The default search pattern is `/mnt/rawdata/**/QC/{,**/}*.raw`. It finds lowercase
`.raw` files directly inside, or recursively below, directories named exactly
`QC`, with at least one directory level between `/mnt/rawdata` and `QC`.

Override the search location if needed (quote the pattern so the shell does not
expand it):

```bash
nextflow run main.nf --raw_glob '/path/to/rawdata/{,**/}QC/{,**/}*.raw'
```

Multiple search patterns can be supplied through a Nextflow parameters JSON file:

```json
{
  "raw_glob": [
    "/mnt/rawdata/instrument1/{,**/}QC/{,**/}*.raw",
    "/mnt/rawdata/instrument2/{,**/}QC/{,**/}*.raw"
  ],
  "allowed_qc_types": ["bsa", "hela"]
}
```

```bash
nextflow run main.nf -params-file params.json
```

## Output and execution

- Prints two tab-separated columns without a header: **basename including `.raw`**
  and **QC processing type**, sorted by basename, one file per line, alongside
  Nextflow's normal console output.
- The QC processing type is the name of the file's immediate parent folder.
  Only `bsa` and `hela` are allowed by default (case-sensitive); other types are
  discarded before listing or task submission. Override `allowed_qc_types` with
  a list in a params JSON file as shown above.
- For example, `/mnt/rawdata/instrument1/QC/bsa/run001.raw` produces
  `run001.raw<TAB>bsa`. A file directly inside `QC`, or inside `BSA`, is discarded
  with the default allowlist.
- Retains `basename`, `qc_type`, and the full `path` as metadata for future database
  filtering and processing.
- Files in different directories with the same basename remain separate entries
  and are processed in separate task directories.
- If nothing passes the filter, prints
  `No .raw files with an allowed QC processing type found.` and exits successfully
  without submitting tasks.
- Discovery and filtering occur once per invocation, outside the per-file tasks.
  There are no containers, database queries, or polling loops.

## Per-file scratch execution

`PREPARE_QC_FILE` receives one metadata/raw-file tuple per task. For now it only
writes `qc_file.tsv` containing the basename and QC type; extend this task with
actual analysis later. Its `prepared` output contains the metadata and the TSV
path for downstream steps.

`nextflow.config` applies these defaults to every process, including future ones:

- Local execution in a unique temporary directory under `/scratch`.
- Raw inputs copied into that directory (`stageInMode = 'copy'`), leaving source
  files untouched. Allow sufficient scratch capacity for concurrently staged files.
- Declared outputs copied back to Nextflow's persistent work directory (normally
  `work/`) on successful completion, after which the task scratch directory is
  removed. This is task scratch, not a relocation of the persistent work directory.

For systemd, run Nextflow in the foreground with this project as the working
directory. The service user needs read/traversal access to `/mnt/rawdata` and
write/traversal access to `/scratch` and the project working directory. Provision
`/scratch` permissions before running; the pipeline does not change them.
A `Type=oneshot` service, optionally triggered by a systemd timer, fits the current
run-once-and-exit behavior.
