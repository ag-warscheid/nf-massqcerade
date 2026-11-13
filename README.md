# nf-massQCerade

A Nextflow DSL2 pipeline for mass-spec QC run discovery and PostgreSQL filtering.
It lists unprocessed, allowed raw-file basenames and their immediate parent folders
(QC processing types). Unprocessed `bsa` files are analyzed with Skyline once
real Skyline resources are supplied; `hela` analysis is not yet implemented.

## Run

Install Nextflow and its supported Java runtime, then run from this directory:

```bash
nextflow run main.nf
```

The current `main.nf` retains your testing pattern for `QEplus044148.raw`.
For all runs, set `--raw_glob '/mnt/rawdata/**/QC/{,**/}*.raw'`. This finds lowercase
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
- Files in different directories with the same basename remain separate entries.
  A database match excludes all files with that extensionless name.
- If nothing passes the filters, prints
  `No unprocessed .raw files with an allowed QC processing type found.` and exits
  successfully. The database query still runs once.
- Discovery and database filtering occur once per invocation. BSA analysis uses
  per-file container tasks; there are no polling loops or database writes.

## PostgreSQL filtering

Uses `nf-sqldb@0.8.0`, requiring Nextflow 26.04.0 or newer. Nextflow downloads
this plugin on first use; `psql` is not required. The Nextflow host needs network
access to PostgreSQL on `bc2-scandium.biozentrum.uni-wuerzburg.de:5432`.

`sqlQuery` reads distinct, non-null values of `rawfile` from table `mslab.qc`
in database `warscheidlab`, using user `nextflow-qc`. It is called exactly once
in the workflow, not inside a per-file operator or process. Comparison is exact
and case-sensitive against the local filename with its final `.raw` extension
removed. The returned names are held in an in-memory set. This is not a cached
task, so `-resume` reads a fresh snapshot. A connection or query failure fails
the workflow rather than treating all local files as unprocessed. This stage
does not insert or update database rows.

All database settings come from environment variables: `PGHOST`, `PGPORT`,
`PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSCHEMA`, `PGTABLE`, and `PGRAWFILE_COLUMN`.
All are required; missing values fail the workflow before querying. Schema,
table and column names must be simple SQL identifiers and are quoted exactly.

Create a private configuration file from the supplied example:

```bash
cp db.conf.example db.conf
chmod 600 db.conf
# Edit db.conf to supply the password and any other settings.
set -a
source ./db.conf
set +a
nextflow run main.nf
```

Nextflow does not automatically load this file; `set -a` exports its assignments
into the environment. For a system-level systemd service, place the file at
`/etc/nf-massQCerade/db.conf`, restrict it to root with mode `0600`, and add:

```ini
[Service]
EnvironmentFile=/etc/nf-massQCerade/db.conf
```

Use plain `NAME='value'` assignments, not `export`, for compatibility with both
bash and systemd. The example uses single quotes; values containing quotes or
newlines require careful escaping appropriate to the loader.

The local `db.conf` is ignored by Git. No password is hardcoded in the pipeline
or supplied as a CLI parameter. This configuration does not read `.pgpass`.
Protect the credential file and avoid sharing resolved Nextflow config dumps,
which may include the password.

## Per-file scratch execution

`BSA_QC` routes only unprocessed `bsa` files to `SKYLINE_BSA`, then to
`SUMMARIZE_BSA`, with one raw file per task. `hela` files are listed but do not
enter this workflow. The database query runs once in the Nextflow JVM, not as
a task, and does not require scratch space.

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
run-once-and-exit behavior. Docker must also be installed and accessible to the
service user. Docker execution is enabled in `nextflow.config`; the Wine container
runs with its default user and output ownership is corrected by Nextflow.

## BSA Skyline analysis

The pipeline now uses your `assets/bsa/bsa-qc.sky` document and `bsa-qc.skyr`
report, named `BSA-QC`. The original `bsa.sky` and `bsa.skyr` dummy files are
retained but no longer selected by default. Override `--bsa_document` and
`--bsa_report_template` to select other filenames in the resource directory. See `assets/bsa/README.md` for the report contract and template
requirements. The workflow fails with a clear message if an unprocessed BSA file
is found while a resource is still a placeholder. The entire resource directory
is staged per task, including companion libraries. Use a clean document without
previously imported runs to prevent contaminating the report.

After loading the database environment:

```bash
nextflow run main.nf \
  --raw_glob '/mnt/rawdata/**/QC/{,**/}*.raw' \
  --bsa_template_dir '/path/to/bsa-resources' \
  --bsa_report_name 'BSA-QC' \
  --outdir '/path/to/results'
```

For discovery/database filtering only, use `--run_bsa false`.

The Skyline image defaults to
`proteowizard/pwiz-skyline-i-agree-to-the-vendor-licenses:latest`; override
`--skyline_container` with a tested tag or digest for reproducible production
runs. By using this image you agree to the vendor licenses described by its
publisher. It runs `wine SkylineCmd` and imports the native raw file directly.
The summarizer uses `python:3.12-bookworm`, which includes `ps` for Nextflow task
metrics (override `--bsa_summary_container`).

Each file is published under `results/bsa/<raw-name-without-extension>/`, e.g.
`results/bsa/QEplus044148/`. Duplicate unprocessed BSA names within one run fail
before task submission to prevent overwrites; narrow the search or use separate
output directories for such files. Outputs are:

- `skyline/bsa.sky`, its generated cache/companion files, and `skyline/skyline.log`.
- `skyline/peptides.tsv`: the original precursor-level report.
- `skyline/chromatograms.tsv`: precursor and product traces defined by the template.
- `bsa_peptide_metrics.tsv`: per-peptide metrics, combining detected charge states.
- `bsa_metrics.json`: filename, QC type, detection counts and a `peptides` array
  containing a separate metrics object for each target peptide. It includes no
  across-peptide averages/medians, source path or peak-shape definition text.

Intensity is integrated area: charge-state areas are summed per peptide.
Retention time, peak height, FWHM and boundary-asymmetry values are median-aggregated
only within a peptide if it has multiple detected charge states. No metrics are
aggregated across different peptides. Your current template has one charge state
per peptide, so each peptide's measurements are preserved directly.
RT and FWHM are in minutes. Peak shape is a
**boundary-asymmetry proxy**, not a tailing factor; see the resource README.
A precursor is considered detected if RT is present and area is positive; this
is not a validated identification/quality threshold. Missing metrics stay null
(JSON) or blank (TSV), and a run with no detected peptides is flagged rather than
assigned zero-valued measurements. Duplicate precursor rows or missing report
columns fail the summary to catch incompatible report definitions.

No successful-run records are written to PostgreSQL yet. Without a later DB
update stage, a subsequent invocation can select the same raw file again.

Run summary tests with `python3 -m unittest discover -s tests`.
