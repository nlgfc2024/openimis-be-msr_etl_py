# CoreMIS MSR ETL Backend Module

`openimis-be-msr_etl` integrates the Malawi UBR API with CoreMIS/openIMIS.

The module is intentionally separate from the generic `api_etl` module. Both modules can remain installed, but `msr_etl` exposes MSR-specific GraphQL names so it does not collide with the generic ETL schema.

## Purpose

The MSR ETL module supports a frontend-driven synchronization cycle:

1. The frontend sends filters: location codes (`district`, `ta`, `village`) and UBR-specific targeting criteria (PMT percentile range, wealth quintiles, classification, gender, age range).
2. The backend fetches matching data from the external UBR API.
3. The backend returns the fetched records to the frontend for preview/selection.
4. The frontend sends selected records back to the backend.
5. The backend transforms and saves the records through the existing openIMIS `individual` and `location` modules.

This cycle is available for both:

- UBR household/individual data.
- UBR geo-location data.

## Installation

The module is a normal openIMIS backend module. In local development, add it to `openimis-be_py/openimis.json`:

```json
{
  "name": "msr_etl",
  "pip": "-e /path/to/openimis-be-msr_etl_py"
}
```

Install openIMIS module requirements as usual from the backend project.

## Configuration

Configuration is loaded from openIMIS `ModuleConfiguration` (module `msr_etl`, layer `be`). Defaults live in `DEFAULT_CONFIG` in `msr_etl/apps.py`.

### Module settings

| Key | Default | Purpose |
|---|---|---|
| `sink_model_lookup_field` | `json_ext__ubr_id` | Field used to match imported individuals to existing ones of the same source (see [Keeping sources apart](#keeping-sources-apart)) |
| `sink_update_existing` | `true` | Update matched individuals instead of skipping them |
| `sink_import_username` | `""` | User the import workflow runs as; empty uses the user who started the import |
| `gql_query_msr_etl_rule_perms` | `["953001"]` | Rights for msr_etl queries |
| `gql_mutation_execute_msr_etl_rule_perms` | `["953002"]` | Rights for import mutations |
| `staging_retention_hours` | `48` | How long synced unit payloads are kept |
| `sync_unit_max_attempts` | `3` | Sync retries per staged unit |
| `sync_sweep_interval_minutes` | `5` | Sweeper interval for orphaned/failed units |
| `sync_orphan_grace_minutes` | `10` | Idle time before the sweeper takes over a job's units |
| `job_stale_after_hours` | `12` | When an unfinished job is marked failed |
| `sources` | `{"ubr": {...}}` | Per-source settings, keyed by `source_type` |

### Sources

Each entry under `sources` is one `source_type`. Its `connector` picks the code that fetches and transforms its data; only sources whose connector is registered are offered for import.

```json
{
  "sources": {
    "ubr": {
      "connector": "msr_api",
      "display_name": "Malawi Social Registry (MSR)",
      "kind": "both",
      "base_url": "https://malawiubr.org/api/v2",
      "households_endpoint_path": "/get_households_data",
      "geo_locations_endpoint_path": "/get_geo_locations",
      "auth_type": "basic",
      "auth_basic_username": "",
      "auth_basic_password": "",
      "auth_bearer_token": "",
      "headers": {"Accept": "application/json"},
      "timeout_seconds": 300,
      "retry_total": 3,
      "retry_backoff_factor": 1.0,
      "percentile_chunk_size": 10,
      "percentile_chunk_delay_seconds": 1.0,
      "verify_ssl": true,
      "ca_bundle_path": "",
      "programme_parameter_id": 2,
      "disability_parameter_id": 6,
      "filter_schema": {"individual": [...], "location": [...]}
    }
  }
}
```

| Key | Purpose |
|---|---|
| `connector` | Registered connector for this source. `ubr` falls back to `msr_api` when unset |
| `display_name` | Name of the programme the source feeds, shown in the frontend's Programme picker and the benefit plan form (e.g. `Rural Micro Enterprise Program (RMEP)`) |
| `source_name` | Name of the system the data comes from, shown in import messages ("downloaded from Public Works Program (PWP)"); defaults to `display_name` |
| `kind` | `individual`, `location` or `both` (default): which imports offer this source |
| `enabled` | `false` turns the source off: it is not offered, its imports and uploads are refused, and for `ubr` the `msrUbr*` queries are refused too. Use it for the default `ubr` source on an instance without MSR |
| `base_url` | API base URL. For `msr_api`, empty falls back to `https://malawiubr.org/api/v2` |
| `households_endpoint_path`, `geo_locations_endpoint_path` | Endpoint paths appended to `base_url` |
| `auth_type` | `noauth`, `basic` or `bearer`, with the matching credential keys; `openimis_jwt` logs in to a remote openIMIS `base_url` via `tokenAuth` with `auth_basic_username`/`auth_basic_password` and sends `Authorization: Bearer` |
| `headers` | Extra request headers |
| `user_agent` | Optional User-Agent; a remote openIMIS needs it listed in its `USER_AGENT_CSRF_BYPASS` env var for list queries outside dev mode |
| `timeout_seconds`, `retry_total`, `retry_backoff_factor` | Per-request timeout and retry policy |
| `percentile_chunk_size`, `percentile_chunk_delay_seconds` | Percentile categories per household request, and the pause between them |
| `verify_ssl`, `ca_bundle_path` | TLS verification; see below |
| `programme_parameter_id`, `disability_parameter_id` | UBR parameter ids read by the adapter |
| `filter_schema` | Filter fields per import kind. Drives the frontend form and the allowlist of accepted `filters` |

#### How saved config combines with defaults

`ModuleConfiguration` replaces top-level keys wholesale, so a saved `sources` would otherwise drop every default under it. `get_source_config()` merges each source's saved settings over that source's `DEFAULT_CONFIG` entry, one level deep:

- A key missing from the saved source falls back to its default (e.g. a saved `sources.ubr` without `filter_schema` gets the default UBR filters).
- A key present in the saved source replaces the default as a whole. A saved `filter_schema` must therefore include both `individual` and `location` if both imports should have filters.
- Sources with no `DEFAULT_CONFIG` entry get only their saved settings.

#### `filter_schema` fields

Each field is `{name, label, type, required?, options?, min?, max?, maxLevel?, cols?}`, with `type` one of `location`, `select`, `multiselect`, `number`, `boolean` or `text`. A `location` field is sent as `district`/`ta`/`gvh`/`village`. The schedule mutations reject any `filters` key that is not in the source's schema for that import.

A `location` field renders one drill-down picker per level (District → TA → GVH → Village); each lists only the children of the level above, and only District is required. `maxLevel` sets how many levels are shown (default: the location module's `Location.MaxLevels`, 4).

`cols` controls the form layout (frontend only):

| Field | `cols` means | Default |
|---|---|---|
| `location` | Level pickers per row; the field itself always takes a full row | All levels on one row |
| Any other type | Fields of this size per row (`2` = half row, `3` = third, `4` = quarter) | `2` |

Values that don't divide 12 round down to the nearest width that fits. On small screens every field takes a full row.

For example, this lays the levels out as District/TA on one row and GVH/Village on the next:

```json
{"name": "location", "label": "Location", "type": "location", "required": true, "maxLevel": 4, "cols": 2}
```

#### TLS

For `CERTIFICATE_VERIFY_FAILED`, keep `verify_ssl` true and set `ca_bundle_path` to the CA chain used by the remote server. Set `verify_ssl` to false only in controlled environments.

### Remote openIMIS source (`openimis_gql`)

Imports verified households and their members from another openIMIS instance, e.g. Jobs-Now (rmep) pulling from the PWP CoreMIS. Individual imports only; locations still come from MSR.

Each unit is one TA (or the single TA/GVH/village given). The connector looks up that location on the remote by code, pages its households 100 at a time (`group` with `parentLocation`, `parentLocationLevel` and `customFilters`), and imports one row per member, matched on `json_ext.ubr_id`.

Source config on the importing instance:

```json
"pwp": {
  "connector": "openimis_gql",
  "display_name": "PWP CoreMIS",
  "kind": "individual",
  "base_url": "https://<pwp-host>/api/graphql",
  "auth_type": "openimis_jwt",
  "auth_basic_username": "<service user>",
  "auth_basic_password": "<secret>",
  "user_agent": "openimis-msr-etl-rmep",
  "household_filters": ["validation_status__exact__string=\"VERIFIED\""],
  "member_filters": {"validation_status": "VERIFIED"},
  "page_size": 100,
  "timeout_seconds": 120,
  "retry_total": 3,
  "verify_ssl": true,
  "filter_schema": {"individual": [{"name": "location", "label": "Location", "type": "location", "required": true}]}
}
```

| Key | Purpose |
|---|---|
| `household_filters` | openIMIS `customFilters` on the household's `json_ext`, as `field__lookup__type=value` (strings quoted). The default selects households verified by household validation |
| `member_filters` | Exact matches on each member's `json_ext`; `{}` keeps every member of a selected household |
| `page_size` | Households per request, capped at 100 (openIMIS `RELAY_CONNECTION_MAX_LIMIT`) |

Each member brings the fields above plus **any other field of the remote individual's `json_ext` that the local `individual_schema` declares**, so a new remote field (e.g. PWP's `business_type`) comes through once it is added to the importing instance's `individual_schema`, with no code change. Undeclared fields are skipped and logged, because the import rejects columns the schema doesn't declare. Household fields stay a fixed list: a household's `json_ext` is copied from its head.

Members without `ubr_id` are skipped. Primary recipients who aren't the household head have no role on the remote membership and are imported with an empty `individual_role`.

#### Remote (PWP) setup

1. **Service user**: a dedicated interactive user with a role holding only group search (`180001`), individual search (`159001`) and location query (`121901`). No mutation rights.
2. **Location access**: with `ROW_SECURITY` on, the user only sees households in locations assigned to it, and openIMIS assignments (`UserDistrict`) count only locations of type `D`, which is the TA level in the MSR hierarchy. Assign every TA the importing instance may read; a TA left out is reported as "not found ... or not visible to its service user".
3. **CSRF bypass**: outside dev mode, openIMIS list queries require a session CSRF token. Set `USER_AGENT_CSRF_BYPASS` on the remote to the source's `user_agent`. The value is matched as a substring, so keep it specific (`openimis-msr-etl-rmep`, not e.g. `python-requests`). Without it, requests fail with a `'csrftoken'` error.
4. **Network/TLS**: the importing instance must reach `base_url`; keep `verify_ssl` true (or set `ca_bundle_path`).

On the importing instance, keep msr_etl's `ModuleConfiguration` row `is_exposed: false`: core's `moduleConfigurations` query returns exposed configurations without a permission check, and this one holds the service user's password.

Logins use `tokenAuth`; the JWT is reused for the job, and an HTTP 401 or an expired/invalid-token error in the response body triggers one fresh login and retry.

### MSR households from a file of form numbers (`msr_form_numbers`)

Imports whole households listed by `form_number` in an uploaded file, each fetched from MSR's `get_households_data`, e.g. Jobs-Now's UPG from SCTP's export. The file is only a list of households; their data comes from MSR and goes through the same adapter as area pulls.

1. **Upload**: `POST /api/msr_etl/form_number_upload/` (multipart: `file`, `source_type`; import rights) reads the form-number column of an `.xlsx`, `.xls` or `.csv`, and stores the list as an `MsrEtlUpload`. The column is found by name ignoring case and spaces, or a single-column file is used as is. Blank rows are ignored, repeats kept once, and non-numbers rejected with their row. The response gives the `upload_id` and those counts.
2. **Import**: the Individuals import with `filters: {"upload_id": ...}`. Units are batches of form numbers; MSR answers one household per request and only with the percentile range set, so each is requested with `lower_percentile_category=0`, `upper_percentile_category=100`. Form numbers MSR doesn't know are logged.

```json
"sctp": {
  "connector": "msr_form_numbers",
  "display_name": "Ultra-Poor Graduation (UPG)",
  "source_name": "Social Cash Transfer Program (SCTP)",
  "kind": "individual",
  "...": "MSR connection settings, as for ubr",
  "form_number_column": "form_number",
  "form_numbers_per_unit": 50,
  "form_number_delay_seconds": 0.2,
  "filter_schema": {"individual": [{"name": "upload_id", "label": "SCTP household file", "type": "file", "required": true}]}
}
```

| Key | Purpose |
|---|---|
| `form_number_column` | Column holding the form numbers (default `form_number`) |
| `form_numbers_per_unit` | Households per staged unit (default 50) |
| `form_number_delay_seconds` | Pause between MSR requests (default none) |

### Locations from an uploaded list (`excel_locations`)

Imports an instance's locations from a file instead of MSR, e.g. the Urban MEP city councils' lists (City → Constituency → Ward → Neighbourhood). Location imports only.

1. **Upload**: `POST /api/msr_etl/upload/` (multipart: `file`, `source_type`; import rights; `form_number_upload/` takes it too) reads an `.xlsx`, `.xls` or `.csv` and stores its places as an `MsrEtlUpload`. A workbook is read from its `locations` sheet, else its first sheet. The response previews the import against the MIS as it is now: locations, new temporary codes, codes replaced, renames, moves and rejected rows.
2. **Import**: the Locations import with `filters: {"upload_id": ...}`. The codes are resolved again when the job runs. Units are one level of one top-level location, so each city imports top-down.

One row per lowest-level location, naming every level above it:

`city_code, city_name, constituency_code, constituency_name, ward_code, ward_name, neighbourhood_code, neighbourhood_name`

Names are required; codes may be blank. A column that looks like a misspelt one of these (e.g. `consituency_code`) refuses the file with a "did you mean" hint, because reading past it would drop every code in it; other extra columns are ignored and listed in the upload result as `ignored_columns`.

- A code on any row applies to every row naming that place. Places are matched by name under their parent, ignoring case and extra spaces.
- A blank city code takes the source's `city_codes` entry, a temporary code.
- Any other blank code becomes a **temporary code**: the parent's code, `T` and a number (`32501T01`, `32501T01T001`). The location is flagged `json_ext.temporary_code`. Real codes may not contain `T`, so the two never collide. A parent with no number left rejects only the place that needed one.
- A place already in the MIS keeps its code. **A real code never changes**: a file that gives a place another real code than the MIS has is rejected for that place and everything under it.
- **A real code given for a place with a temporary code replaces it on the same location**, so whatever points at the location (individuals, households) follows. Temporary codes under it take the new prefix, including places left out of the file. Each replacement is stored in `MsrEtlLocationCodeChange`; `location_file.current_location_code(type, code)` maps an old code to the current one, for records written before the change (the Kobo import, in the next PR, maps submitted codes through it). `location_file.former_location_codes(type, code)` goes the other way, and when enrolment is installed it is registered with `enrolment.locations`, so enrolment's `location_code` conditions also match answers given with a replaced code.

```json
"council_locations": {
  "connector": "excel_locations",
  "display_name": "City council location lists",
  "kind": "location",
  "city_codes": {"Zomba": "ZA"},
  "filter_schema": {"location": [{"name": "upload_id", "label": "Location list (Excel)", "type": "file", "required": true}]}
}
```

| Key | Purpose |
|---|---|
| `city_codes` | Temporary codes for cities given without one, by name |
| `location_levels` | The file's levels, top first: `[{"type", "code_column", "name_column", "code_digits"}]`. Defaults to the four above, with 2, 2 and 3 digits below the city |

**Kobo dropdowns**: the MIS is the only source of locations, and a Kobo form's `select_one_from_file` questions get a copy of its lists: `cities.csv` (`name,label`), `wards.csv` (`name,label,city`) and `neighbourhoods.csv` (`name,label,city,ward,location_name`).

- **Automatic**: a Kobo source with `"push_location_choices": true` gets the lists after every location list import, as a `kobo_location_choices_push` job.
  - A file whose content Kobo already has is left alone. A changed one replaces the form's media file of that name, and the form is redeployed so it serves the new list. The redeploy keeps the form as it is: a form closed to submissions stays closed.
  - A form with changes that aren't deployed yet is not redeployed, because a redeploy would publish those changes too. The job ends partial and says so; redeploy the form in Kobo.
  - An hourly check pushes again to a form that is behind the lists, e.g. if Kobo was unreachable after an import.
  - `location_choice_cities` limits a form to some cities (default: all).
  - Replacing media and redeploying needs edit rights on the form. `location_choices_auth_token` gives the push its own token, so the import's `auth_token` can stay read-only; without it the push uses `auth_token`.
- **By hand**: `python manage.py export_kobo_location_choices --push <source_type>` does the same now. `--out <dir> [--cities <code> ...]` only writes the files.

### Applications from a Kobo form (`kobo`)

Imports the submissions of one KoboToolbox form as Individuals, e.g. Urban MEP applications. Individual imports only.

- **What a run takes**: the submissions Kobo has and the MIS hasn't stored (compared by Kobo `_id`, listed ids-only), plus stored ones still `RECEIVED`, i.e. an earlier run failed on them. So nothing is skipped for good: a page that fails is fetched by the next run. Units are up to `page_size` submissions.
- **Kept for good**: every submission pulled is stored in `KoboSubmission` with its raw answers, its outcome and the Individual it created, updated or was held from.
- **Answers**: each answer goes under its field name without the group path (`applicant/first_name` → `first_name`). The national ID is upper-cased without spaces, `location_code` is mapped through `current_location_code()` and given the MIS name, and `kobo_uuid` and `submission_time` are added. A submission without a national ID, name or date of birth, or with a location the MIS doesn't have, is not imported; its `KoboSubmission` says why.
- **Only declared answers are imported**: the individual import refuses columns its `individual_schema` doesn't declare, so other answers stay on the `KoboSubmission` only. The sink refuses to start if a match field isn't in the schema, since then every repeat application would be held.
- **Matching, on national ID within the source** (`lookup_field`):
  - not in the MIS: a new Individual;
  - in the MIS with the same `match_fields` (default first name, surname, date of birth and sex; case and extra spaces ignored): the record is updated;
  - in the MIS with any of them different: **held**, with the differences, and the record is left as it is.
  Applications with the same national ID in one run are handled in order, so a repeat is compared with the record the first one created.
- **One run at a time** per source: the schedule, the webhook and Pull Data all start runs through a lock (`MsrEtlSourceRun`), so two runs can't create the same applicant twice. A run not heard from for `kobo_run_stale_minutes` (module setting, default 30) no longer holds it, so a dead worker doesn't block the source.
- **When it runs**: every `kobo_import_interval_minutes` (module setting, default 15; `"scheduled": false` turns it off for a source), on Pull Data, and when Kobo calls `POST /api/msr_etl/kobo_webhook/<source_type>/` with the `X-Webhook-Secret` header (only the header, so the secret stays out of proxy logs). The webhook only starts a run, and is off without a `webhook_secret`. Scheduled and webhook runs run as `sink_import_username`.

```json
"kobo": {
  "connector": "kobo",
  "display_name": "Urban MEP applications (Kobo)",
  "kind": "individual",
  "base_url": "https://<kobo-host>",
  "asset_uid": "<form uid>",
  "auth_type": "token",
  "auth_token": "<read-only API token>",
  "webhook_secret": "<shared secret>",
  "page_size": 100,
  "lookup_field": "json_ext__national_id",
  "match_fields": ["first_name", "last_name", "dob", "sex"],
  "filter_schema": {"individual": []}
}
```

| Key | Purpose |
|---|---|
| `asset_uid` | The Kobo form |
| `auth_type: token`, `auth_token` | Kobo's `Authorization: Token` |
| `lookup_field` | The key matching an application to an existing Individual of the source (any source can set one; it falls back to `sink_model_lookup_field`) |
| `match_fields` | What must also match for a repeat application to update the record |
| `national_id_field`, `location_field` | The answers holding the national ID and the location code (default `national_id`, `location_code`) |
| `webhook_secret` | Turns the webhook on |

#### Applicant documents

Kobo is switched off after the application period, so every file applicants attached is copied into the MIS file storage, whatever the submission's outcome (imported, held, no national ID...). Nothing is overwritten or deleted.

- **Register**: when a submission is stored, each of its attachments gets an `ApplicantDocument`: the Kobo reference (form, submission `_id`, attachment `uid`), the question it answers (`question_xpath`; the document type is its field name), file name and type. It is linked to the Individual the submission created, updated or was held from.
- **Download**: a `kobo_documents_download` job, started after each Kobo import and on each scheduled tick while documents are waiting, fetches every document not stored yet and saves it with Django's `default_storage` under `<kobo_documents_path>/<source>/<kobo _id>/<document type>_<attachment uid>.<ext>`: nothing personal in the path. It records the size and sha256. A file already at that path is never overwritten (the storage picks a new name). A file larger than `kobo_document_max_bytes` (default 100 MB), or with an unexpected attachment uid, is refused. A failed download is retried by the next runs, up to `kobo_document_max_attempts` (default 5). When Kobo itself fails (unreachable, 401/403, 429 or 5xx), the run stops without counting an attempt against any document, so an outage never uses them up. `manage.py kobo_documents_retry [--source kobo]` puts documents that used up their attempts back in the queue with fresh attempts.
- **Open**: `GET /api/msr_etl/individuals/<individual id>/documents/<document id>/` streams a stored document to a user with the `applicant_document_perms` right (default `953003`; give it to document reviewers only), only if the document belongs to that Individual and the user may see the Individual (its location limits). Otherwise it's 404, whether or not the document exists. PDFs and images open in the browser; other files download. Every opening is logged in `ApplicantDocumentAccess`.
- **Table**: `GET /api/msr_etl/individuals/<individual id>/documents/<document id>/table/` gives a stored spreadsheet (`.xlsx` or CSV) as its visible sheets' rows of text, so the page can show it as a table. It is read on request with `openpyxl` (through `defusedxml`); the stored file is not changed. Blank rows and columns around the content are dropped, and each sheet is capped at `kobo_table_max_rows` rows and `kobo_table_max_columns` columns (default 1000 and 50; `truncated` says so). Files over `kobo_table_max_bytes` (default 20 MB), and other types, get a 400. The same right and Individual checks apply, and each showing is logged with the `table` disposition.
- **List**: the `applicantDocuments(individualId)` query gives an Individual's documents with the form's question as label, status, size, and the URL to open each when the user has the right, plus a `tableUrl` for spreadsheets.

#### Reviewing submissions

The `koboSubmissions(sourceType, status, search, first, offset)` query lists Kobo submissions with their outcome, for the **Kobo applications** tab of the MSR ETL page.

- **Right**: `kobo_submission_perms` (default `953004`; give it to reviewers only, as submissions hold personal data). None configured means no access. A submission linked to an Individual is listed only if the user may see that Individual (its location limits); one linked to none (no national ID, invalid) is listed to everyone with the right.
- **List**: newest first, filtered by outcome (`status`) and `search` (any part of the national ID, or a Kobo id), up to 100 a page. Each has its national ID, applicant names, reason, and documents stored out of attached.
- **Held**: a held submission comes with `comparison`, each match field (`match_fields`, default first name, last name, date of birth, sex) with its form label, the value in the MIS as the record is now, the value applied, and whether they differ (case and extra spaces ignored). It is the same comparison the import holds a submission on.
- **Counts**: `summary` counts the submissions by outcome and their documents by status, over the search but not the outcome filter.

#### Reacting to an imported application

Other modules can act on each application without msr_etl depending on them: `msr_etl.signals.kobo_submission_applied` is sent once an application has created (`IMPORTED`) or updated (`UPDATED`) its Individual, after the transaction commits, with `submission`, `individual` and `status`. Held and refused applications don't send it. `msr_etl.signals.applicant_document_stored` is sent, with `document`, once an applicant's document has been downloaded and stored; documents are downloaded after their application is imported, so this is when a module reading a file can act on it. A receiver that raises is logged and doesn't interrupt the import or the download.

```python
from msr_etl.signals import kobo_submission_applied

def on_applied(sender, submission, individual, status, **kwargs):
    ...

kobo_submission_applied.connect(on_applied)
```

#### Before switching Kobo off

`manage.py kobo_reconcile [--source kobo] [--checksums] [--json report.json]` checks, after the final transfer, that the MIS holds everything Kobo has. It is read-only, and exits with an error while there are gaps, each listed with what fixes it:

- **not in MIS**: submissions Kobo has and the MIS hasn't stored (run the import).
- **unfinished**: stored but still `RECEIVED` (run the import again).
- **unregistered**: an attachment of a stored submission with no `ApplicantDocument`.
- **not stored**: documents pending or failed (wait for the download, or `kobo_documents_retry`).
- **missing files**: stored documents whose file isn't in the file storage.
- **wrong size**: a stored file that is empty or not the size downloaded (checked on every run).
- **checksum mismatch** (with `--checksums`, which re-reads every file): a stored file that differs from what was downloaded.

Kobo's submission list is paged until Kobo's own count is reached, and fewer rows than that is an error rather than a short list. The report says whether the form is still open in Kobo: close it before the final check, or more may arrive after it. Submissions the MIS keeps that Kobo no longer has (deleted there) are counted, not treated as gaps. `--json` writes the full report, with every item rather than the first 50 of each gap.

#### The form in the MIS

The Kobo form is kept as data, so the MIS can follow it without hand edits.

- **Form versions**: `kobo_form.normalise_form()` reads a form, from Kobo's API or an exported XLSForm, into its steps (groups), questions and choice labels. Each version is kept in `KoboFormVersion`. Every Kobo run stores the deployed version if it is new, so each submission is shown with the form it was filled in on (its `__version__`). A submission whose version isn't stored (sent before the first sync) shows its raw answers instead, since another version's labels could be wrong for it.
- **The individual schema comes from the form**: `python manage.py kobo_form --source <source_type> [--xlsform <file>] [--schema-out <file>] [--individual-config <file>]` stores the form (from Kobo, or from an exported XLSForm) and writes the schema: one property per answer, titled with its question and typed for the import (`integer`, `number`, else `string`), with `national_id` unique and the Kobo references added. `--individual-config` sets `individual_schema` in an individual module config file, e.g. in coremis-configs. Re-run it after a form change, since the import refuses answers the schema doesn't declare.
- **An application as the form**: the `koboApplications(individualId)` query returns an Individual's applications, newest first, each with its status and reason, form version, and its answers laid out as the form's steps: question labels, choice labels for select answers, and MIS names for city, ward and neighbourhood answers. Questions an applicant didn't reach are left out. It needs the individual search right and follows the individual's location limits.

### Keeping sources apart

Each source's data stays its own, so an instance can host several programmes that each use one source (e.g. Jobs-Now: RMEP from `pwp`, UPG from `sctp`) without them sharing people or households. On an instance with a single source nothing changes.

- **Tag**: every imported individual gets `json_ext.data_source`, the source's key in `sources` (not its connector). A benefit plan names the source it takes people from with the same key, `json_ext.data_source` (see the individual module's `data_source.py`).
- **Matching**: an import only matches and updates existing individuals of its own source. Records without a tag (e.g. created by hand) belong to the default source, `ubr`.
- **Households** get the same `json_ext.data_source` from their members on import, and keep it when their head changes (it is never copied from the head). Codes stay as sent (e.g. the form number); an import only matches existing households of its own source.
- **Locations** are shared by every source and are not tagged.

## GraphQL API

All fields are namespaced with `msr` to avoid conflicts with the generic `api_etl` module.

### Fetch UBR Individuals

Use this query to fetch household records from UBR. The response contains raw UBR records so the frontend can preview and select records before saving.

```graphql
query FetchMsrUbrIndividuals(
  $district: String!
  $ta: String!
  $gvh: String
  $village: String
  $lowerPercentileCategory: Int
  $upperPercentileCategory: Int
  $wealthQuintiles: [Int]
  $classification: [Int]
  $gender: String
  $minAge: Int
  $maxAge: Int
) {
  msrUbrIndividuals(
    district: $district
    ta: $ta
    gvh: $gvh
    village: $village
    lowerPercentileCategory: $lowerPercentileCategory
    upperPercentileCategory: $upperPercentileCategory
    wealthQuintiles: $wealthQuintiles
    classification: $classification
    gender: $gender
    minAge: $minAge
    maxAge: $maxAge
  ) {
    count
    district
    ta
    village
    individuals
  }
}
```

Example variables (narrowly targeted fetch):

```json
{
  "district": "101",
  "ta": "10101",
  "gvh": "1010101",
  "village": "10101001",
  "lowerPercentileCategory": 0,
  "upperPercentileCategory": 20,
  "wealthQuintiles": [1, 2, 3],
  "gender": "Female",
  "minAge": 18,
  "maxAge": 60
}
```

**Location filters**:

| Argument | Meaning | UBR param | Default |
|----------|---------|-----------|---------|
| `district` | District code (required) | `district_code` | none |
| `ta` | Traditional authority code (required) | `traditional_authority_code` | none |
| `gvh` | Group Village Head code | `group_village_head_code` | not sent |
| `village` | Village code | `village_code` | all villages in TA |

**Targeting filters** (all optional — forwarded directly to the UBR API):

| Argument | Meaning | UBR param | Default |
|----------|---------|-----------|---------|
| `lowerPercentileCategory` | Lower bound of PMT percentile range (0–100) | `lower_percentile_category` | `0` |
| `upperPercentileCategory` | Upper bound of PMT percentile range (0–100) | `upper_percentile_category` | `10` |
| `wealthQuintiles` | List of wealth quintile IDs to include | `wealth_quintile` (comma-separated) | `[1, 2, 3]` (Poorest, Poorer, Poor) |
| `classification` | Alternative quintile override — replaces `wealthQuintiles` when provided | `wealth_quintile` | not sent |
| `gender` | Gender string as returned by UBR (e.g. `"Male"`, `"Female"`) | `gender` | not sent |
| `minAge` | Minimum age of household members | `minAge` | not sent |
| `maxAge` | Maximum age of household members | `maxAge` | not sent |

Wealth quintile values:

| ID | Label |
|----|-------|
| 1 | Poorest |
| 2 | Poorer |
| 3 | Poor |
| 4 | Better |
| 5 | Rich |

Backend behavior:

- `district` and `ta` are required for household queries and imports.
- `gvh` and `village` are optional, but a village can only be supplied together with its parent GVH.
- When both `gvh` and `village` are provided, the backend verifies the complete District → TA → GVH → Village hierarchy.
- Every outbound UBR location parameter comes from the frontend request; the backend validates but does not derive missing parameters.
- The requested percentile range is split into non-overlapping inclusive chunks before calling UBR. With the default size of `10`, `0–20` becomes `0–9`, `10–19`, and `20–20`.
- Each successful percentile chunk is transformed and pushed immediately. Batch identifiers include the chunk bounds, and reruns use `json_ext__ubr_id` to distinguish existing individuals from new records.
- A later chunk failure does not roll back earlier successful workflow imports; the failed chunk bounds are included in the ETL error so the operation can be diagnosed and safely rerun.
- Each import results in a UBR API call with all selected location relationship parameters.
- `classification` takes precedence over `wealthQuintiles` when both are supplied.
- Location codes are validated against active openIMIS `Location` records before any UBR API call is made.

### Save Selected Individuals

After preview/selection, send selected raw UBR household records back to the backend.

```graphql
mutation SaveMsrUbrIndividuals($individuals: [GenericScalar]!) {
  saveMsrUbrIndividuals(input: {
    individuals: $individuals
  }) {
    internalId
  }
}
```

The backend then:

1. Transforms UBR household members with `UBRIndividualAdapter`.
2. Splits existing and new individuals with `IndividualImportSink`.
3. Saves through `IndividualImportService` and the configured individual import/update workflows.

### Fetch UBR Locations

Use this query to fetch UBR geo-location data. The response is grouped into batches by openIMIS location type.

```graphql
query FetchMsrUbrLocations($district: String, $ta: String, $village: String) {
  msrUbrLocations(district: $district, ta: $ta, village: $village) {
    count
    batches {
      dataType
      count
      locations
    }
  }
}
```

Example variables:

```json
{
  "district": "101",
  "ta": "10101"
}
```

Returned batch types:

- `D`: District
- `W`: Traditional authority/catchment level used by openIMIS
- `V`: Village

### Save Selected Locations

After preview/selection, send selected location batches back to the backend.

```graphql
mutation SaveMsrUbrLocations($locationBatches: [GenericScalar]!) {
  saveMsrUbrLocations(input: {
    locationBatches: $locationBatches
  }) {
    internalId
  }
}
```

The backend accepts batches in either of these shapes:

```json
{
  "dataType": "V",
  "locations": []
}
```

or:

```json
{
  "data_type": "V",
  "data": []
}
```

The backend then:

1. Ensures default Malawi regions exist.
2. Transforms UBR geo-location records with `UBRLocationAdapter`.
3. Creates or updates openIMIS `Location` records through `LocationImportSink`.

### Full ETL Execution (server-side pipeline)

The module exposes a direct ETL execution mutation that runs the full fetch-transform-save pipeline in a single server-side operation, without a frontend preview step. All UBR individual filters are supported:

```graphql
mutation ExecuteMsrEtlService {
  executeMsrEtlService(input: {
    nameOfService: "UBRIndividualService"
    district: "101"
    ta: "10101"
    gvh: "1010101"
    village: "10101001"
    lowerPercentileCategory: 0
    upperPercentileCategory: 20
    wealthQuintiles: [1, 2, 3]
    gender: "Female"
    minAge: 18
    maxAge: 60
  }) {
    internalId
  }
}
```

Supported `nameOfService` values:

- `UBRIndividualService` — fetches and saves household member records.
- `UBRLocationService` — fetches and saves geo-location records.

> For the frontend preview/select/save workflow, prefer `msrUbrIndividuals`, `saveMsrUbrIndividuals`, `msrUbrLocations`, and `saveMsrUbrLocations` instead.

## Permissions

Queries require:

```python
MsrEtlConfig.gql_query_msr_etl_rule_perms
```

Mutations require:

```python
MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms
```

Default rights:

- Query: `953001`
- Mutation: `953002`

## Module Architecture

### ETL pipeline

```
GraphQL query / mutation
        │
        ▼
   DataSource          ← pulls raw records from UBR API (ubr_source.py)
        │
        ▼
   DataAdapter         ← transforms UBR records into openIMIS-compatible dicts (ubr_adapter.py)
        │
        ▼
    DataSink           ← upserts into openIMIS Individual / Location modules (sinks/)
```

For the preview workflow the pipeline is split across two round trips:
- **Query** → `DataSource.fetch()` only (returns raw records to the frontend).
- **Mutation** → `DataAdapter` + `DataSink` only (receives selected records from the frontend).

### Import job progress

Scheduled imports (`jobs.py`) download every unit into `MsrEtlSyncUnit` first, then sync them. Progress on the job (`AsyncJob`) is counted in records (individuals or locations), not units:

- `total` is set once downloading finishes, to the number of records downloaded; until then it is empty. UBR individual pulls count household members.
- `processed` advances by a unit's records once that unit is done: synced, or failed with no retries left.

| Metric | Meaning |
|---|---|
| `staged` | Records downloaded |
| `synced` | Records sent to openIMIS |
| `skipped` | Records the adapter dropped as invalid (e.g. a member with no name or date of birth) |
| `errors` | Records in units that failed after all retries |
| `download_errors` | Units that failed to download (their record count is unknown) |

`synced` + `skipped` + `errors` add up to `total`. The job's `message` shows the current phase and is cleared when the job closes.

### Key files

| File | Responsibility |
|------|---------------|
| `msr_etl/schema.py` | GraphQL query and mutation registration |
| `msr_etl/gql_queries.py` | MSR-specific GraphQL output types |
| `msr_etl/gql_mutations.py` | Save and execute mutations |
| `msr_etl/services/base.py` | `MsrETLService` abstract base class |
| `msr_etl/services/ubr_service.py` | `UBRIndividualService`, `UBRLocationService` |
| `msr_etl/sources/ubr_source.py` | UBR API fetch logic and filter building |
| `msr_etl/adapters/ubr_adapter.py` | UBR-to-openIMIS record transformation |
| `msr_etl/sinks/individual_import_sink.py` | Sync to the openIMIS individual module |
| `msr_etl/sinks/location_import_sink.py` | Sync to the openIMIS location module |
| `msr_etl/models.py` | `UBRWealthQuintiles` and `UBRRegion` enums |

## Development Notes

Run a syntax check from the repository root:

```bash
openimis-be_py/.venv/bin/python -m compileall -q openimis-be-msr_etl_py/msr_etl
```

Run focused Django tests from the backend project when a PostgreSQL test database is available:

```bash
cd openimis-be_py/openIMIS
../.venv/bin/python manage.py test msr_etl.tests
```

## MSR geospatial import ownership

MSR ETL owns the v3 geospatial provider, v2 verified-membership calls, credentials,
pagination, signed-file retrieval, staging, retries and source/district write
ordering. It does not require the Mapping package. The existing geographic
location source delegates to `msr_etl.providers`; household imports retain their
existing source/endpoint behavior.

Use the existing Location import screen/source `msr_geo_v3`. Its schema reuses
`location.MwDistrictPicker` and passes `district_uuid`; the backend resolves the
reviewed MSR district ID and rechecks existing import rights and district scope.

```graphql
mutation Import($input: ScheduleMsrUbrLocationsImportMutationInput!) {
  scheduleMsrUbrLocationsImport(input: $input) { clientMutationId internalId }
}
```

```json
{"input":{"sourceType":"msr_geo_v3","filters":{"district_uuid":"COREMIS_DISTRICT_UUID"},"clientMutationId":"UNIQUE_REQUEST_ID"}}
```

Core mutation tracking/jobs provide progress and cancellation. Geometry is
retrieved/validated while staging and then published into CoreMIS's local
GeographicFeature store. CoreMIS Mapping reads this store without contacting
MSR. Last accepted geometry is retained on delivery failure, and authoritative
withdrawal/restoration follows accepted publication revisions.

Existing legacy callers may construct sources with `msr_district_id`; new UI
requests use `district_uuid`. The old Mapping-owned import mutation is retired.

Portable provider checks: `python -m msr_etl.tests.run_geo_unit`.
Host checks (disposable PostgreSQL schema):

```bash
python manage.py shell -c 'from msr_etl.tests.run_geo_host import run; run()'
```

Deployment utilities: `migrate_geo_ownership` previews by default (`--apply` saves),
and `materialize_msr_geography --source-type msr_geo_v3 --district-id 13 --download`
seeds local display publications from existing accepted references. Finish
imports and stop old workers before migration. See the Mapping repository's
`docs/MSR_IMPORT_OWNERSHIP.md` for the coordinated deployment/rollback procedure.
## Household GPS retention

The existing MSR household import now retains valid household coordinates through
CoreMIS's normal upload and household approval workflow. See
[Household GPS retention](docs/HOUSEHOLD_GPS_RETENTION.md) for validation,
configuration compatibility, tests and activation limits. Boundary synchronization
continues using its separate source configuration.
