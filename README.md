# nf-massQCerade

A Nextflow DSL2 pipeline for mass-spec QC run discovery and PostgreSQL filtering.
It lists unprocessed, allowed raw-file basenames and their immediate parent folders
(QC processing types). Mass-spec analysis is not yet implemented.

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
- Files in different directories with the same basename remain separate entries.
  A database match excludes all files with that extensionless name.
- If nothing passes the filters, prints
  `No unprocessed .raw files with an allowed QC processing type found.` and exits
  successfully. The database query still runs once.
- Discovery and database filtering occur once per invocation. There are no
  containers or polling loops.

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

The current workflow lists unprocessed files; no per-file analysis task is
currently defined. `unprocessed_files` emits individual metadata records for
future per-file processing. The database query runs in the Nextflow JVM, not as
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
run-once-and-exit behavior.
