# nf-massQCerade

A Nextflow DSL2 pipeline for mass-spec QC run discovery, PostgreSQL filtering,
BSA Skyline analysis and QC result write-back.

On each invocation it:

1. Finds lowercase `.raw` files under `QC` directories.
2. Keeps files whose immediate parent directory is an allowed QC type
   (`bsa` and `hela` by default).
3. Removes files whose extensionless name is already present in the configured
   PostgreSQL table.
4. For every unprocessed `bsa` file, runs Skyline, summarizes the BSA report and
   writes the results back to PostgreSQL.
5. For every unprocessed `hela` file, runs a MaxQuant protein database search
   against the FASTA file given by `hela_fasta`, extracts QC metrics from the
   MaxQuant tables and writes them back to PostgreSQL.

## Requirements

- Nextflow 26.04.0 or newer with a supported Java runtime. The pipeline uses
  `nf-sqldb@0.8.0`, which Nextflow downloads on first use.
- Docker installed and accessible to the user running Nextflow for BSA analysis.
  The default Skyline and summarizer images are pulled from their registries.
- [`uv`](https://docs.astral.sh/uv/) on `PATH` for the PostgreSQL write-back.
  It is not needed for discovery-only runs.
- Read and directory-traversal access to the raw data tree
  (`/mnt/rawdata` by default).
- A writable `/scratch` directory for BSA analysis, with enough capacity for
  concurrently staged raw files and Skyline resources.
- Write access to the project directory and to the output directory.
- Network access from the Nextflow host to the PostgreSQL server, and the
  database environment variables described below.

`psql` is not required.

## Database configuration

Every run queries PostgreSQL, including discovery-only runs, so the database
environment must be available even when BSA analysis is disabled.
`nextflow.config` builds the `nf-sqldb` `qc` connection from these variables;
`main.nf` and `bin/write_qc.py` also require them for the query and write-back.

| Variable | Purpose |
|---|---|
| `PGHOST` | PostgreSQL host |
| `PGPORT` | PostgreSQL port, an integer from 1 to 65535 |
| `PGDATABASE` | database name |
| `PGUSER` | database user |
| `PGPASSWORD` | database password |
| `PGSCHEMA` | schema holding the QC table |
| `PGTABLE` | QC table |
| `PGRAWFILE_COLUMN` | column holding the raw-file name |

All eight are required. `PGSCHEMA`, `PGTABLE` and `PGRAWFILE_COLUMN` must match
`[A-Za-z_][A-Za-z0-9_]*`; they are validated and quoted as SQL identifiers.
Missing or invalid values fail the workflow before discovery.

Create a private environment file from the supplied example:

```bash
cp db.conf.example db.conf
chmod 600 db.conf
# Edit db.conf to supply the password and any other settings.
set -a
source ./db.conf
set +a
nextflow run main.nf
```

Nextflow does not load `db.conf` automatically; `set -a` exports its assignments
into the environment. For a system-level systemd service, place the file at
`/etc/nf-massQCerade/db.conf`, restrict it to root with mode `0600`, and add:

```ini
[Service]
EnvironmentFile=/etc/nf-massQCerade/db.conf
```

Use plain `NAME='value'` assignments, not `export`, for compatibility with both
bash and systemd. Values containing quotes or newlines need escaping appropriate
to the loader.

The local `db.conf` is ignored by Git. No password is hardcoded in the pipeline
or supplied as a CLI parameter. Because `PGPASSWORD` is always set, libpq's
`~/.pgpass` fallback is not used. Protect the credential file and avoid sharing
resolved Nextflow config dumps, which may include the password.

## Run

After loading the database environment:

```bash
nextflow run main.nf
```

The defaults in `nextflow.config` are:

| Parameter | Default |
|---|---|
| `raw_glob` | `/mnt/rawdata/QEplus/QC/{,**/}*.raw` |
| `allowed_qc_types` | `['bsa', 'hela']` |
| `run_bsa` | `true` |
| `bsa_template_dir` | `${projectDir}/assets/bsa` |
| `bsa_document` | `bsa-qc.sky` |
| `bsa_report_template` | `bsa-qc.skyr` |
| `bsa_report_name` | `BSA-QC` |
| `skyline_container` | `proteowizard/pwiz-skyline-i-agree-to-the-vendor-licenses:latest` |
| `bsa_summary_container` | `ghcr.io/astral-sh/uv:python3.12-bookworm` |
| `run_hela` | `true` |
| `hela_fasta` | `/home/pve/2026_04_sp_9606_human.fasta` |
| `hela_mqpar` | `${projectDir}/assets/mqpar.xml` |
| `maxquant_container` | `registry.bc2-silicon.biozentrum.uni-wuerzburg.de/biochem2/maxquant_v2.7.5.0:18b731e` |
| `hela_metrics_container` | `ghcr.io/astral-sh/uv:python3.12-bookworm` |
| `outdir` | `${launchDir}/results` |
| `cleanup_workdirs` | `true` |

The default `raw_glob` matches every lowercase `.raw` file directly inside, or
recursively below, `/mnt/rawdata/QEplus/QC`. Edit it in `nextflow.config` or
override it on the command line, quoting the pattern so the shell does not
expand it:

```bash
nextflow run main.nf --raw_glob '/mnt/rawdata/**/QC/{,**/}*.raw'
```

This matches lowercase `.raw` files directly inside, or recursively below,
directories named exactly `QC`.

Multiple search patterns can be supplied through a Nextflow parameters JSON
file:

```json
{
  "raw_glob": [
    "/mnt/rawdata/instrument1/{,**/}QC/{,**/}*.raw",
    "/mnt/rawdata/instrument2/{,**/}QC/{,**/}*.raw"
  ],
  "allowed_qc_types": ["bsa", "hela"],
  "run_bsa": true,
  "outdir": "/path/to/results"
}
```

```bash
nextflow run main.nf -params-file params.json
```

`allowed_qc_types` must be a list of non-empty strings; a scalar supplied on the
command line is rejected. For discovery and database filtering only, use
`--run_bsa false`. That skips Skyline, resource validation and write-back, but
still queries PostgreSQL.

## Discovery and filtering

- The immediate parent folder name selects the QC processing type. For example,
  `/mnt/rawdata/instrument1/QC/bsa/run001.raw` is typed as `bsa`.
- Only `bsa` and `hela` are allowed by default, case-sensitively. Other types are
  discarded before task submission. A file whose parent directory is
  `QC` or `BSA` is discarded with the default allowlist.
- Each file keeps `basename`, `qc_type` and the full `path` as metadata.
- The database match is against the local filename with its final `.raw`
  extension removed. A match excludes all local files with that extensionless
  name. Files in different directories with the same basename otherwise remain
  separate candidates.
- If no files pass the filters, the pipeline prints
  `No unprocessed .raw files with an allowed QC processing type found.` and exits
  successfully. The database query still runs once.

Discovery and filtering occur once per invocation. The query runs in the
Nextflow JVM, not as a task, and does not require scratch space. BSA analysis is
performed by per-file tasks; there are no polling loops.

## PostgreSQL read

The workflow calls `sqlQuery` exactly once, outside per-file operators and
processes:

```sql
SELECT DISTINCT "<PGRAWFILE_COLUMN>" AS rawfile
FROM "<PGSCHEMA>"."<PGTABLE>"
WHERE "<PGRAWFILE_COLUMN>" IS NOT NULL
```

The returned names are held in an in-memory set. Comparison is exact and
case-sensitive. This is not a cached task, so `-resume` reads a fresh database
snapshot. A connection or query failure fails the workflow rather than treating
all local files as unprocessed. The read stage does not modify the database;
results are written by `WRITE_BSA_QC` and `WRITE_HELA_QC`.

## BSA Skyline analysis

The repository ships the default resources:

- `assets/bsa/bsa-qc.sky`: the Skyline document.
- `assets/bsa/bsa-qc.skyr`: the report template, whose view is named `BSA-QC`.

The defaults select these files. Override `--bsa_template_dir`,
`--bsa_document`, `--bsa_report_template` and `--bsa_report_name` to use other
resources. The document and report template must be filenames inside the
resource directory, not paths. `bsa_report_name` must name a view defined in the
report template. The entire resource directory is staged for each `SKYLINE_BSA`
task, including companion libraries.

With `run_bsa` enabled, the workflow rejects a missing resource, or a resource
whose text still contains `DUMMY_BSA_RESOURCE`, with a clear error when
unprocessed BSA files are present. Use a clean document without previously
imported runs to prevent contaminating the report.

Example production invocation:

```bash
nextflow run main.nf \
  --raw_glob '/mnt/rawdata/**/QC/{,**/}*.raw' \
  --bsa_template_dir '/path/to/bsa-resources' \
  --bsa_report_name 'BSA-QC' \
  --outdir '/path/to/results'
```

`SKYLINE_BSA` runs one raw file per task using `wine SkylineCmd`, imports the
native raw file, applies the report template and writes a precursor-level TSV
report. `SUMMARIZE_BSA` then converts that report into JSON and TSV metrics.
Duplicate unprocessed BSA basenames within one run fail before task submission
to prevent overwrites; narrow the search or use separate output directories for
such files.

### Report contract

The report must be a single-run, single-label, precursor-level report containing
these columns:

- `PeptideSequence`
- `PrecursorCharge`
- `BestRetentionTime`
- `TotalArea`
- `MaxHeight`
- `MaxFwhm`
- `MinStartTime`
- `MaxEndTime`

Missing columns, empty peptide/charge values and duplicate
`(PeptideSequence, PrecursorCharge)` rows fail the summary.

### Containers

The Skyline image defaults to
`proteowizard/pwiz-skyline-i-agree-to-the-vendor-licenses:latest`; override
`--skyline_container` with a tested tag or digest for reproducible production
runs. By using this image you agree to the vendor licenses described by its
publisher.

The summarizer runs `uv run --no-project python` in
`ghcr.io/astral-sh/uv:python3.12-bookworm`. Override `--bsa_summary_container`
with an image that provides `uv` (and `ps` if you want Nextflow process metrics).

### Outputs

Each raw file is published under `${params.outdir}/bsa/<raw-name-without-extension>/`,
for example `results/bsa/QEplus044148/`:

```text
results/bsa/<run_id>/
├── skyline/
│   ├── bsa.sky
│   ├── bsa.skyd
│   ├── peptides.tsv
│   └── skyline.log
├── bsa_metrics.json
├── bsa_peptide_metrics.tsv
└── qc_writeback.json
```

Skyline may create additional companion/cache files in `skyline/`.

- `skyline/bsa.sky`: the resulting Skyline document.
- `skyline/peptides.tsv`: the original precursor-level report.
- `skyline/skyline.log`: Skyline command output.
- `bsa_peptide_metrics.tsv`: one metrics row per target peptide and precursor
  charge.
- `bsa_metrics.json`: an object with `rawfile` (including `.raw`), `qc_type`,
  `status` and `results`.
- `qc_writeback.json`: the write-back receipt, described below.

`results` is a JSON array with one object per precursor. The fields are
`peptide`, `precursor_charge`, `detected`, `retention_time_min`,
`intensity_area`, `peak_height`, `peak_width_fwhm_min` and
`boundary_asymmetry`. The TSV uses the same column order.

Intensity is the integrated area for that precursor. Retention time, peak height,
FWHM and boundary asymmetry are reported per precursor, without aggregation
across charge states. RT and FWHM are in minutes. Peak shape is a
**boundary-asymmetry proxy**, not a tailing factor:

```text
boundary_asymmetry = (MaxEndTime - BestRetentionTime)
                     / (BestRetentionTime - MinStartTime)
```

It is reported only when the precursor is detected and
`MinStartTime < BestRetentionTime < MaxEndTime`; otherwise it is null.

A precursor is considered detected if both `BestRetentionTime` and `TotalArea`
are present and finite, RT is non-negative and area is positive. This is not a
validated identification or quality threshold. All metrics for an undetected
precursor are null in JSON and blank in TSV. A detected precursor can still have
an individual metric null or blank when its value is missing or non-finite
(blank, `#N/A`, `N/A`, `NA`, `NaN`).

A peptide is counted as detected if any of its charge states is detected. The
summary status is:

- `ok` if all target peptide sequences are detected,
- `missing_peptides` if some are detected,
- `no_detected_peptides` if none are detected, including an empty report.

The summary intentionally contains no averages, medians, source path or
peak-shape definition text. Database provenance is stored separately in
`processing_software`.

## HeLa MaxQuant search

`MAXQUANT_HELA` (`modules/hela_qc.nf`) runs one MaxQuant search per unprocessed
`hela` raw file in `maxquant_container`. The FASTA file is a required parameter:

```bash
nextflow run main.nf --hela_fasta /path/to/human.fasta
```

All search settings come from the template `hela_mqpar` (default
`assets/mqpar.xml`), which must list exactly one raw file and one FASTA file.
The FASTA identifier parse rule in the template must match the FASTA headers;
the default `>.*\|(.*)\|` fits UniProt headers. For each task the template is
copied and these values are set with `MaxQuantCmd --changeParameter`:

- `filePaths`: the staged raw file,
- `fastaFilePath`: the staged `hela_fasta`,
- `numThreads`: the task CPUs (2).

`MaxQuantCmd` accepts only one `--changeParameter` per call and writes
`filePaths` as plain text, which MaxQuant reads as an empty list. The task
therefore calls it once per parameter, restores the `<string>` element and
checks the final values before starting the search. The image entrypoint is
overridden (`--entrypoint ""`) so Nextflow can run its task wrapper.

MaxQuant writes its `combined/` folder next to the staged raw file. A failed
MaxQuant job leaves an `*.error.txt` file in `combined/proc` while `MaxQuantCmd`
still exits with status 0, so the task fails and prints those errors when any
are present. It also fails if `proteinGroups.txt` is missing or empty. The task
requests 2 CPUs and 8 GB. Use `--run_hela false` to skip the search.

The template must be compatible with MaxQuant 2.7.5. In particular,
`msmsParamsArray` must contain an `ASTRAL` entry, otherwise MS/MS preparation
fails with `The given key 'ASTRAL' was not present in the dictionary`.

Outputs are published under `${params.outdir}/hela/<run_id>/`:

```text
results/hela/<run_id>/
├── maxquant/
│   ├── txt/            # MaxQuant tables (proteinGroups.txt, peptides.txt, evidence.txt, summary.txt, ...)
│   ├── mqpar.xml       # the parameter file actually used
│   └── maxquant.log    # MaxQuantCmd output
├── hela_metrics.json   # extracted QC metrics
└── qc_writeback.json   # write-back receipt
```

### HeLa metrics

`EXTRACT_HELA_METRICS` runs `bin/maxquant_extract_metrics.py` (standard library
only) with `uv run --no-project python` in `hela_metrics_container`. It requires
`evidence.txt`, `proteinGroups.txt`, `msms.txt` and `msmsScans.txt` in the txt
folder and computes the metrics from `evidence.txt`, after removing decoy
(`Reverse`) hits. `hela_metrics.json` contains `rawfile` (including `.raw`),
`qc_type` (`hela`), `status` and `results`.

The status is `ok`, or `no_identifications` if `evidence.txt` has no non-decoy
rows. `results` is a JSON object; values that cannot be computed (for example
the SEM of fewer than two values) are null. Percentages are relative to the
number of non-decoy evidence rows unless stated otherwise:

| Key | Value |
|---|---|
| `contaminant_intensity_percent` | contaminant share of the summed intensity |
| `log2_mean_intensity_sample`, `log2_sem_intensity_sample` | log2 of the mean and of the SEM of non-contaminant intensities |
| `log2_mean_intensity_contaminant`, `log2_sem_intensity_contaminant` | the same for contaminants |
| `modified_peptides_percent` | rows whose `Modifications` is not `Unmodified` |
| `acetyl_protein_nterm_peptides_percent` | rows with `Acetyl (Protein N-term)`, alone or with other modifications |
| `oxidation_m_peptides_percent` | rows with any `Oxidation (M)` |
| `ids_over_relative_rt` | `[{relative_rt_percent, count}]`: identifications per relative-RT bin |
| `mean_retention_length_over_relative_rt` | `[{relative_rt_percent, mean_retention_length_min}]`: mean retention length per relative-RT bin |
| `msms_count_{1,2,3}_percent`, `msms_count_gt3_percent` | rows by `MS/MS count` |
| `{uncalibrated,calibrated}_mass_error_ppm_{q25,median,q75}` | mass error quartiles (linear interpolation) |
| `peptide_count`, `protein_group_count` | distinct `Peptide ID` and `Protein group IDs` values |
| `charge_{1,2,3,4}_percent`, `charge_gt4_percent` | rows by precursor charge |
| `max_retention_time_min` | maximum retention time |

Both RT profiles use the same bins: `relative_rt_percent` is the retention time
as a percentage of the maximum retention time, rounded to the nearest integer
(0 to 100). Bins without identifications are omitted.

These follow the metrics of the original automq extraction script, ported from
pandas to the standard library, with two deliberate changes: both RT profiles
share the rounded bins (the original truncated the retention-length bins), and
acetylated peptides are counted regardless of further modifications (the
original counted only peptides whose sole modification was acetylation).

## Writing results to PostgreSQL

After `SUMMARIZE_BSA` or `EXTRACT_HELA_METRICS` succeeds, `WRITE_BSA_QC` or
`WRITE_HELA_QC` (`modules/write_qc.nf`, `bin/write_qc.py`) writes one row per raw
file to the configured table
(`PGSCHEMA.PGTABLE`). The table must have these columns:

| Column | Value |
|---|---|
| `PGRAWFILE_COLUMN` (for example `rawfile`) | raw name without `.raw` |
| `qc_type` | `bsa` or `hela` |
| `processing_software` | JSON provenance object, described below |
| `status` | BSA: `ok`, `missing_peptides` or `no_detected_peptides`; HeLa: `ok` or `no_identifications` |
| `results` | BSA: JSON array from `bsa_metrics.json` (one object per precursor); HeLa: JSON object from `hela_metrics.json` |

For BSA, `processing_software` has this shape:

```json
{
  "skyline": {
    "container": "<skyline_container>",
    "document": "<bsa_document>",
    "report_template": "<bsa_report_template>",
    "report_name": "<bsa_report_name>",
    "version": "<Skyline software_version from the generated bsa.sky>",
    "document_sha256": "<SHA-256 of the input .sky file>",
    "report_template_sha256": "<SHA-256 of the input .skyr file>"
  },
  "summary": {
    "script": "summarize_bsa.py",
    "sha256": "<SHA-256 of bin/summarize_bsa.py>",
    "container": "<bsa_summary_container>"
  }
}
```

For HeLa:

```json
{
  "maxquant": {
    "container": "<maxquant_container>",
    "mqpar_template": "<file name of hela_mqpar>",
    "fasta": "<file name of hela_fasta>",
    "version": "<MaxQuant Version from txt/parameters.txt>",
    "mqpar_template_sha256": "<SHA-256 of the mqpar.xml template>",
    "fasta_sha256": "<SHA-256 of the FASTA file>"
  },
  "summary": {
    "script": "maxquant_extract_metrics.py",
    "sha256": "<SHA-256 of bin/maxquant_extract_metrics.py>",
    "container": "<hela_metrics_container>"
  }
}
```

The writer runs in one transaction with a 60-second lock timeout under a
`SHARE ROW EXCLUSIVE` table lock. It updates rows matching both the rawfile and
`qc_type`, or inserts a row if none match. The supplied schema has no unique key,
so `ON CONFLICT` is not used. Values are bound parameters, and identifiers are
validated and quoted. The database role needs `USAGE` on the schema and
`SELECT`, `INSERT` and `UPDATE` on the table.

A database failure, such as a foreign-key violation for a rawfile that is not
registered in the referenced table, rolls back the transaction and fails the
task. No receipt is written. After a successful commit, `qc_writeback.json` is
published next to the other results:

```json
{
  "rawfile": "QEplus044148",
  "qc_type": "bsa",
  "action": "inserted"
}
```

`action` is `inserted` or `updated`. The receipt is written after the commit, so
if only the receipt cannot be written, the row is already committed but the task
fails; rerunning refreshes the receipt.

Both writers run on the Nextflow host with `container null`, `scratch false` and
`cache false`, so it inherits the `PG*` variables without embedding credentials
in task scripts or container configuration. The host needs
[uv](https://docs.astral.sh/uv/) on `PATH`. The task invokes `bin/write_qc.py`
through `uv run --project <pipeline dir> python ...`, which creates a virtual
environment from `pyproject.toml` (psycopg 3 with bundled libpq) on first use, so
nothing needs to be installed with pip. For TLS, libpq honors `PGSSLMODE`,
`PGSSLROOTCERT` and related variables.

## Execution and scratch

`nextflow.config` sets these defaults:

- Local execution.
- A unique temporary task directory under `/scratch`.
- `stageInMode = 'copy'`, so inputs are copied into scratch and source files are
  left untouched. Allow sufficient scratch capacity for concurrently staged
  files.
- Docker execution with `fixOwnership = true`. Containers run as the service
  user by default, so the files they create in scratch belong to the user that
  deletes the scratch directory. The Skyline Wine container requires its
  root-owned Wine prefix, so `SKYLINE_BSA` runs as root, opts out of scratch and
  relies on `fixOwnership` to reclaim its work files after the task.

The BSA, HeLa and write-back processes publish their outputs to `${params.outdir}`
with `mode: 'copy'`; the outputs also remain in Nextflow's work directory until
they are cleaned up, as described in the next section.

`WRITE_BSA_QC` and `WRITE_HELA_QC` opt out of scratch and containers, as
described above, and stage their inputs with `stageInMode 'symlink'` instead of
the global `copy`: they run on the host and read the upstream results in place,
so no second copy of the MaxQuant tables or Skyline output is made.
`SKYLINE_BSA` also opts out of scratch because it runs as root. The other
processes use the defaults: `SKYLINE_BSA` requests 2 CPUs and 8 GB,
`SUMMARIZE_BSA` 1 CPU and 1 GB, and `EXTRACT_HELA_METRICS` 1 CPU and 2 GB.

For systemd, run Nextflow in the foreground with this project as the working
directory. The service user needs read/traversal access to `/mnt/rawdata` and
write/traversal access to `/scratch`, the project working directory and the
output directory. Provision `/scratch` permissions before running; the pipeline
does not change them. A `Type=oneshot` service, optionally triggered by a systemd
timer, fits the current run-once-and-exit behavior. Docker must also be installed
and accessible to the service user.

`-resume` reuses successful `SKYLINE_BSA`, `SUMMARIZE_BSA`, `MAXQUANT_HELA` and
`EXTRACT_HELA_METRICS` tasks, but the database read is always fresh and the
writers always run again. Re-running a writer updates the existing result row.

## Disk space and cleanup

Every result exists twice: in the Nextflow work directory and, copied by
`publishDir`, in `${params.outdir}`. The work-directory copy dominates (the
MaxQuant `txt/` tables are several hundred MB per HeLa file), so a sample's task
directories are deleted as soon as its results are safe.

`CLEANUP_WORKDIRS` (`modules/cleanup.nf`, `bin/cleanup_workdirs.py`) runs per
sample after its write-back task and deletes the task directories of the
processes that produced its results: `SKYLINE_BSA` and `SUMMARIZE_BSA` for `bsa`,
`MAXQUANT_HELA` and `EXTRACT_HELA_METRICS` for `hela`. The write-back task
directories only hold symlinks and a receipt and are kept. A task directory is
deleted only if all of these hold:

- the write-back receipt (`qc_writeback.json`) shows `inserted` or `updated`, so
  the database commit succeeded. Without a receipt the cleanup task does not run;
- every output file of the task exists in `${params.outdir}/<qc_type>/<run_id>/`
  with the same size. Publishing can lag behind the task, so the cleanup waits up
  to two minutes for the files to appear;
- the path is exactly `<workdir>/<2 hex>/<30 hex>` below the Nextflow work
  directory and contains `.command.sh`. Anything else is refused.

If a check fails, that task directory is kept and the cleanup task reports an
error. `errorStrategy 'ignore'` means this does not fail the QC run. The cleanup
runs on the Nextflow host with `container null` and needs `uv`, like the writers.

Resume is unaffected for samples that did not finish. If a write-back fails, no
receipt exists, so that sample keeps all its task directories and
`nextflow run main.nf -resume` continues from the last successful step, for
example by repeating only the write-back after a database outage. Samples that
completed are already in the database and are skipped by the discovery filter,
so they never need their deleted tasks. If you delete such a database row to
reprocess a file, its tasks run again from the start.

The default error strategy aborts the run at the first failed task. A sample
that was written to the database but whose cleanup task had not run yet keeps its
task directories, and because it is now in the database it is skipped in later
runs, so nothing cleans it up automatically.

Set `--cleanup_workdirs false` to keep every task directory, for example when
debugging. Not covered: task directories of runs from before this mechanism
existed, of tasks that failed, and of samples interrupted as described above.
Remove old ones with
`nextflow clean -f -before <run name>` (use `nextflow log` to list run names),
which only deletes work directories and leaves `${params.outdir}` untouched.

## Tests

Run the tests from the project directory:

```bash
uv run python -m unittest discover -s tests
```

The tests do not need a database or Nextflow. SQL write tests use a mocked connection and are
skipped if psycopg is not available.
