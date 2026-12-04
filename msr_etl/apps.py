from django.apps import AppConfig

MODULE_NAME = "msr_etl"

DEFAULT_CONFIG = {
    "sink_model_lookup_field": "json_ext__ubr_id",
    "sink_update_existing": True,
    "sink_import_username": "",

    "gql_query_msr_etl_rule_perms": ["953001"],
    "gql_mutation_execute_msr_etl_rule_perms": ["953002"],

    "staging_retention_hours": 48,
    "sync_unit_max_attempts": 3,
    "sync_sweep_interval_minutes": 5,
    "sync_orphan_grace_minutes": 10,
    "job_stale_after_hours": 12,
    # How often Kobo sources are checked for new submissions (a webhook can start a run sooner)
    "kobo_import_interval_minutes": 15,
    # A Kobo run not heard from for this long no longer blocks the next one (its worker died)
    "kobo_run_stale_minutes": 30,
    # Applicant documents copied from Kobo: where they go in the file storage, how often a failing one is retried,
    # and the right to open them (national IDs and bank statements: give it to document reviewers only)
    "kobo_documents_path": "kobo_documents",
    "kobo_document_max_attempts": 5,
    # A larger attachment is refused rather than stored
    "kobo_document_max_bytes": 100 * 1024 * 1024,
    # A spreadsheet shown in the page as a table: rows and columns per sheet, and the largest file read
    "kobo_table_max_rows": 1000,
    "kobo_table_max_columns": 50,
    "kobo_table_max_bytes": 20 * 1024 * 1024,
    "applicant_document_perms": ["953003"],
    # Reviewing Kobo submissions (held ones, no national ID...): personal data, give it to reviewers only
    "kobo_submission_perms": ["953004"],
    "sources": {
        "msr_geo_v3": {
            "enabled": False,
            "connector": "msr_geo_v3",
            "kind": "location",
            "display_name": "MSR geospatial publications",
            "source_name": "MSR",
            "source_instance": "msr-malawi",
            "base_url": "http://localhost:8080",
            "auth_type": "bearer",
            "auth_bearer_token": "",
            "timeout_seconds": 60,
            "filter_schema": {"location": [
                {"name": "district_uuid", "label": "District", "type": "district", "required": True,
                 "helpText": "Import publications and verified memberships for a reviewed CoreMIS district link."},
            ]},
        },
        "ubr": {
            "connector": "msr_api",
            "auth_type": "noauth",  # noauth, basic, bearer
            "auth_basic_username": "",
            "auth_basic_password": "",
            "auth_bearer_token": "",
            "base_url": "",
            "households_endpoint_path": "/get_households_data",
            "geo_locations_endpoint_path": "/get_geo_locations",
            "headers": {},
            "timeout_seconds": 300,
            "retry_total": 3,
            "retry_backoff_factor": 1.0,
            "percentile_chunk_size": 10,
            "percentile_chunk_delay_seconds": 1.0,
            "verify_ssl": True,
            "ca_bundle_path": "",
            "programme_parameter_id": 2,
            "disability_parameter_id": 6,
            "filter_schema": {
                "individual": [
                    {"name": "location", "label": "Location", "type": "location", "required": True},
                    {
                        "name": "wealth_quintiles", "label": "Wealth Quintile / Classification",
                        "type": "multiselect",
                        "options": [
                            {"value": 1, "label": "Poorest"},
                            {"value": 2, "label": "Poorer"},
                            {"value": 3, "label": "Poor"},
                            {"value": 4, "label": "Better Off"},
                            {"value": 5, "label": "Rich"},
                        ],
                    },
                    {"name": "lower_percentile_category", "label": "Lower Percentile Category",
                     "type": "number", "min": 0, "max": 100},
                    {"name": "upper_percentile_category", "label": "Upper Percentile Category",
                     "type": "number", "min": 0, "max": 100},
                    {
                        "name": "gender", "label": "Gender", "type": "select",
                        "options": [{"value": "Male", "label": "Male"}, {"value": "Female", "label": "Female"}],
                    },
                    {"name": "minAge", "label": "Min Age", "type": "number", "min": 0},
                    {"name": "maxAge", "label": "Max Age", "type": "number", "min": 0},
                    {"name": "has_labour", "label": "Household Has Labour", "type": "boolean"},
                    {"name": "labour_constrained", "label": "Household Is Labour Constrained", "type": "boolean"},
                    {
                        "name": "household_head_gender", "label": "Household Head Gender", "type": "select",
                        "options": [{"value": 1, "label": "Male-headed"}, {"value": 2, "label": "Female-headed"}],
                    },
                    {
                        "name": "excluded_programme_codes", "label": "Exclude Programmes", "type": "multiselect",
                        "options": [
                            {"value": "1", "label": "Social Cash Transfer"},
                            {"value": "2", "label": "Public Works Programme"},
                            {"value": "3", "label": "VSL/COMSIP"},
                            {"value": "4", "label": "Microfinance"},
                        ],
                    },
                ],
                "location": [
                    {"name": "location", "label": "Location", "type": "location", "required": True, "maxLevel": 3},
                ],
            },
        },
    },
}


class MsrEtlConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = MODULE_NAME

    sink_model_lookup_field = None
    sink_update_existing = None
    sink_import_username = None

    gql_query_msr_etl_rule_perms = None
    gql_mutation_execute_msr_etl_rule_perms = None

    staging_retention_hours = None
    sync_unit_max_attempts = None
    sync_sweep_interval_minutes = None
    sync_orphan_grace_minutes = None
    job_stale_after_hours = None
    kobo_import_interval_minutes = None
    kobo_run_stale_minutes = None
    kobo_documents_path = None
    kobo_document_max_attempts = None
    kobo_document_max_bytes = None
    kobo_table_max_rows = None
    kobo_table_max_columns = None
    kobo_table_max_bytes = None
    applicant_document_perms = None
    kobo_submission_perms = None

    sources = None
    _legacy_ubr_config = {}

    @classmethod
    def _load_config(cls, cfg):
        legacy_keys = {'auth_type': 'auth_type', 'auth_basic_username': 'auth_basic_username',
                       'auth_basic_password': 'auth_basic_password', 'auth_bearer_token': 'auth_bearer_token',
                       'source_headers': 'headers', 'ubr_programme_parameter_id': 'programme_parameter_id'}
        cls._legacy_ubr_config = {target: cfg[key] for key, target in legacy_keys.items() if key in cfg}
        # Saved configuration may predate staging/sweeper settings.
        for field in DEFAULT_CONFIG.keys() | cfg.keys():
            if hasattr(MsrEtlConfig, field):
                setattr(MsrEtlConfig, field, cfg.get(field, DEFAULT_CONFIG.get(field)))

    @classmethod
    def get_source_config(cls, source_type):
        """
        Config for a source_type: saved keys over that source's DEFAULT_CONFIG entry, since ModuleConfiguration replaces the whole "sources" key
        """
        defaults = DEFAULT_CONFIG["sources"].get(source_type) or {}
        saved = (cls.sources or {}).get(source_type) or {}
        legacy = cls._legacy_ubr_config if source_type == 'ubr' else {}
        return {**defaults, **legacy, **saved}

    def ready(self):
        from core.models import ModuleConfiguration
        cfg = ModuleConfiguration.get_or_default(self.name, DEFAULT_CONFIG)
        self._load_config(cfg)
        from msr_etl.household_gps import connect_signals
        connect_signals()
        self._share_location_code_history()

    @staticmethod
    def _share_location_code_history():
        """Let enrolment's conditions on answered location codes also match codes replaced since (no-op without
        enrolment, or with an enrolment that has no such hook)."""
        from django.apps import apps

        if not apps.is_installed("enrolment"):
            return
        try:
            from enrolment.locations import register_location_code_history
        except ImportError:
            return
        from msr_etl.location_file import former_location_codes

        register_location_code_history(former_location_codes)
