# omeka2dsp

omeka2dsp is a historical migration tool. It migrated the research data of [Stadt.Geschichte.Basel (SGB)](https://stadtgeschichtebasel.ch/) from Omeka S to the [DaSCH Service Platform (DSP)](https://www.dasch.swiss/) for long-term preservation.
The production migration to DSP is complete. It finished on 11 December 2026. See the [production run](https://dokumentation.stadtgeschichtebasel.ch/omeka2dsp/docs/full-run/#production-run) for the results.
No further production migration is required.
This repository preserves the migration software, data model, and workflow.

[![Code license](https://img.shields.io/github/license/Stadt-Geschichte-Basel/omeka2dsp.svg)](LICENSE.md)
[![GitHub issues](https://img.shields.io/github/issues/Stadt-Geschichte-Basel/omeka2dsp.svg)](https://github.com/Stadt-Geschichte-Basel/omeka2dsp/issues)

[![DOI](https://zenodo.org/badge/1001454961.svg)](https://doi.org/10.5281/zenodo.25120570)
[![Software Heritage](https://archive.softwareheritage.org/badge/origin/https://github.com/Stadt-Geschichte-Basel/omeka2dsp/)](https://archive.softwareheritage.org/browse/origin/?origin_url=https://github.com/Stadt-Geschichte-Basel/omeka2dsp)

```mermaid
graph LR
  model[Data model file] --> provision[omeka2dsp provision]
  provision --> dsp[DSP API]
  omeka[Omeka S API or snapshot] --> sync[omeka2dsp sync]
  sync --> dsp
  sync --> ingest[DSP ingest]
```

## Archive and reuse

The project closed on 31 December 2026. This repository is a read-only archive.
There is no maintenance or support.

- **Final release:** v1.0.0, Concept DOI [10.5281/zenodo.25120570](https://doi.org/10.5281/zenodo.25120570). Later documentation commits on `main` do not change the release.
- **Obtain:** Download the v1.0.0 release from GitHub or Zenodo. You can fork the repository under the licences below.
- **Cite:** Use [CITATION.cff](CITATION.cff).
- **Install and use:** See [Setup](#setup), [Commands](#commands), and [Usage](#usage).
- **Dependencies:** You need your own Omeka S and DSP instances and your own credentials. uv installs the Python dependencies.
- **Known limits:** Three records (for example `dataset100359`) have Omeka values without a DSP value because of field mapping. See [issue 213](https://github.com/Stadt-Geschichte-Basel/stadtgeschichtebasel.ch/issues/213).
- **Accessibility:** Read the [accessibility statement](https://github.com/Stadt-Geschichte-Basel/.github/blob/main/ACCESSIBILITY.md).
- **Contact:** info@stadtgeschichtebasel.ch works until the end of 2031. There is no guarantee of a response.

## Documentation

- [Architecture](docs/architecture/index.qmd): modules, sync flow, and safety rules.
- [Data model](docs/datamodel/index.qmd): DSP classes, lists, and the mapping table.
- [Full run](docs/full-run/index.qmd): steps, run time, and the known DSP ingest errors.

## Setup

You need [uv](https://docs.astral.sh/uv/). uv installs Python 3.15 when it is not on your computer.

```bash
git clone https://github.com/Stadt-Geschichte-Basel/omeka2dsp.git
cd omeka2dsp
uv sync --extra dev
cp example.env .env
```

Then write your values into `.env`.

## Settings

omeka2dsp reads `.env` and the environment.
If a required value is missing, the command stops before it connects to a server.

| Variable             | Required | Default                       | Content                                                           |
| -------------------- | -------- | ----------------------------- | ----------------------------------------------------------------- |
| `API_HOST`           | yes      |                               | DSP API, for example `https://api.dasch.swiss`.                   |
| `INGEST_HOST`        | yes      |                               | DSP ingest service, for example `https://ingest.dasch.swiss`.     |
| `PROJECT_SHORT_CODE` | yes      |                               | DSP project short code, for example `0856`.                       |
| `DSP_USER`           | yes      |                               | DSP user email.                                                   |
| `DSP_PWD`            | yes      |                               | DSP password.                                                     |
| `ONTOLOGY_NAME`      | no       | `SGB`                         | Name of the project ontology on DSP.                              |
| `ITEM_SET_ID`        | no       | `10780`                       | Omeka item set to sync.                                           |
| `OMEKA_API_URL`      | no       | `https://omeka.unibe.ch/api/` | Omeka S API.                                                      |
| `KEY_IDENTITY`       | no       |                               | Omeka API key. Without a key, private items are missing.          |
| `KEY_CREDENTIAL`     | no       |                               | Omeka API key secret.                                             |
| `HTTP_TIMEOUT`       | no       | `30` (seconds)                | Timeout for each request.                                         |
| `INGEST_TIMEOUT`     | no       | `600` (seconds)               | Timeout for each file upload. Use `3600` for files of several GB. |
| `DSP_RETRIES`        | no       | `20`                          | Retries when DSP answers 429 Too Many Requests.                   |
| `MAX_INGEST_BYTES`   | no       | no limit                      | Files above this size are not ingested.                           |
| `SYNC_WORKERS`       | no       | `4`                           | Items that sync at the same time. `1` syncs one item at a time.   |

## Commands

This section is a historical reference. Do not run these commands against the production DSP project.
To reuse the software, use your own Omeka S and DSP instances.

| Command                    | Effect                                                                                            |
| -------------------------- | ------------------------------------------------------------------------------------------------- |
| `omeka2dsp provision`      | Create the DSP project, lists, ontology, properties, and classes that `sync` needs. Run it first. |
| `omeka2dsp sync`           | Copy the items of the item set and their media to DSP.                                            |
| `omeka2dsp add-text-class` | Create the `Text` class. This is the class step of `provision`.                                   |

## Usage

```bash
# Check the payloads and log the planned changes. Write nothing to DSP.
uv run omeka2dsp sync --dry-run --ids-file test_ids.txt

# Sync all items of the item set.
uv run omeka2dsp sync

# Sync two items.
uv run omeka2dsp sync --id abb13025 --id abb14375

# Sync 2 random items.
uv run omeka2dsp sync --sample 2
```

To upload clean data, make a snapshot with [sgb-data-validator](https://github.com/Stadt-Geschichte-Basel/sgb-data-validator) first (`sgb download`, `sgb transform`).
Then give the snapshot directory to `sync`:

```bash
uv run omeka2dsp sync --snapshot SNAPSHOT_DIR --ids-file test_ids.txt --dry-run
uv run omeka2dsp sync --snapshot SNAPSHOT_DIR --ids-file test_ids.txt
```

After the upload, do a second dry run.
It may log `would create` only for the records that had errors in the upload.
All other records must log "exists already, no changes".

Each `sync` run writes its log to `data_2_dasch.log` and replaces the old log.
Give `--log-file FILE` to keep the log of each run.

| Option            | Effect                                                             |
| ----------------- | ------------------------------------------------------------------ |
| `--snapshot DIR`  | Read items and media from a snapshot directory.                    |
| `--id ID`         | Select the item with this `dcterms:identifier`. You can repeat it. |
| `--ids-file FILE` | Select the identifiers in a file, one on each line.                |
| `--sample N`      | Select N random items.                                             |
| `--dry-run`       | Check the payloads and log the changes. Write nothing to DSP.      |
| `--recreate ID`   | Erase a media record in the wrong class and create it again.       |
| `--log-file FILE` | Write the log to this file. The default is `data_2_dasch.log`.     |

### provision

`omeka2dsp provision` reads `data/data_model_dasch.json` and creates what DSP lacks.
Each step reads DSP first and creates only the missing items. The command never changes or deletes an item on DSP.
The default is a dry run. It logs the planned requests and writes nothing.
After `--apply`, the command reads everything back and checks that nothing is left to create.
The short code comes from `PROJECT_SHORT_CODE`. The [full run](docs/full-run/index.qmd#provision) page lists the rights that each step needs.

```bash
# Log the planned requests. Write nothing to DSP.
uv run omeka2dsp provision

# Create the missing items.
uv run omeka2dsp provision --apply
```

| Option            | Effect                                                                  |
| ----------------- | ----------------------------------------------------------------------- |
| `--dry-run`       | Log the planned requests. Write nothing. This is the default.           |
| `--apply`         | Send the requests.                                                      |
| `--model FILE`    | Read this data model file. The default is `data/data_model_dasch.json`. |
| `--log-file FILE` | Write the log to this file. The default is `provision.log`.             |

### add-text-class

`omeka2dsp add-text-class` runs the class step of `provision` for the `Text` class only.
It logs the planned request. Add `--apply` to send it. This needs a DSP user with project-admin rights.

## Checks

```bash
uv run --locked --extra dev pytest test/
uv run --locked --extra dev ruff check src test
uv run --locked --extra dev ruff format --check src test
uv run --locked --extra dev ty check src test
```

CI runs the same four checks.

## Support and contributions

There is no maintenance or support. The project does not review issues or pull requests.
Read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## Citation

Cite the software as [CITATION.cff](CITATION.cff) states.
Use the Concept DOI [10.5281/zenodo.25120570](https://doi.org/10.5281/zenodo.25120570) for general references. It always resolves to the latest version.
Use the version DOI of a release to cite one exact state.

## Authors

- **Stadt.Geschichte.Basel**: [Stadt-Geschichte-Basel](https://github.com/Stadt-Geschichte-Basel)
- **Nico Görlich**: initial scripts, [koilebeit](https://github.com/koilebeit)

## License

- Code: GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later). See [LICENSE.md](LICENSE.md).
- Data: Creative Commons Attribution 4.0 International. See [LICENSE-CCBY.md](LICENSE-CCBY.md).

Stadt.Geschichte.Basel holds a licence for the use of Euclid Circular B in this project. The font files are retained in the project's repositories, releases and archival artefacts to preserve the original presentation. The fonts are proprietary and are not covered by the code or content licences. The project licence does not transfer to recipients. Anyone reusing the project with these fonts must obtain their own appropriate licence from [Swiss Typefaces](https://www.swisstypefaces.com/fonts/euclid/).
