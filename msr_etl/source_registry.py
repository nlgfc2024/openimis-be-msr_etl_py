from typing import Dict, Final, Tuple, Type

from msr_etl.adapters import (
    DataAdapter, ExcelLocationAdapter, KoboIndividualAdapter, OpenimisHouseholdAdapter, UBRIndividualAdapter,
    UBRLocationAdapter,
)
from msr_etl.apps import MsrEtlConfig
from msr_etl.sources import (
    DataSource, ExcelLocationSource, KoboSubmissionSource, MsrFormNumberSource, OpenimisHouseholdSource, UBRIndividualSource, UBRLocationSource,
)

from msr_etl.adapters.msr_geo_adapter import MsrGeoAdapter
from msr_etl.sources.msr_geo_source import MsrGeoSource

ConnectorRegistry = Dict[str, Tuple[Type[DataSource], Type[DataAdapter]]]
DEFAULT_SOURCE_TYPE: Final = "ubr"
DEFAULT_CONNECTOR: Final = "msr_api"

INDIVIDUAL_CONNECTOR_REGISTRY: ConnectorRegistry = {
    "msr_api": (UBRIndividualSource, UBRIndividualAdapter),
    "openimis_gql": (OpenimisHouseholdSource, OpenimisHouseholdAdapter),
    # Households listed by form number in an uploaded file (e.g. UPG's SCTP export), fetched from MSR
    "msr_form_numbers": (MsrFormNumberSource, UBRIndividualAdapter),
    # Applications submitted through a Kobo form (e.g. Urban MEP)
    "kobo": (KoboSubmissionSource, KoboIndividualAdapter),
}

# Connectors whose records need their own sink; the others use the kind's default
_INDIVIDUAL_SINKS = {
    "kobo": "msr_etl.sinks.kobo_individual_import_sink.KoboIndividualImportSink",
}

LOCATION_CONNECTOR_REGISTRY: ConnectorRegistry = {
    "msr_api": (UBRLocationSource, UBRLocationAdapter),
    "msr_geo_v3": (MsrGeoSource, MsrGeoAdapter),
    # A location list uploaded as a file (e.g. the city councils' wards and neighbourhoods)
    "excel_locations": (ExcelLocationSource, ExcelLocationAdapter),
}


def location_sink_class(source_type=None):
    from msr_etl.sinks import LocationImportSink
    from msr_etl.sinks.msr_geo_sink import MsrGeoSink
    return MsrGeoSink if get_connector(source_type) == "msr_geo_v3" else LocationImportSink


class UnknownSourceType(Exception):
    pass


def resolve_individual_source(source_type=None):
    return _resolve(INDIVIDUAL_CONNECTOR_REGISTRY, source_type, "individual")


def resolve_location_source(source_type=None):
    return _resolve(LOCATION_CONNECTOR_REGISTRY, source_type, "location")


def get_connector(source_type=None):
    key = source_type or DEFAULT_SOURCE_TYPE
    connector = MsrEtlConfig.get_source_config(key).get("connector")
    if not connector and key == DEFAULT_SOURCE_TYPE:
        return DEFAULT_CONNECTOR
    return connector


def _resolve(registry, source_type, label):
    key = source_type or DEFAULT_SOURCE_TYPE
    if not _supports_kind(key, label):
        raise UnknownSourceType(f"Source type '{key}' is not configured for {label} imports")
    try:
        return registry[get_connector(key)]
    except KeyError:
        raise UnknownSourceType(f"Unknown {label} data source_type: '{key}'")


def list_individual_source_types():
    """source_types whose connector supports individual imports."""
    return _list_for_kind(INDIVIDUAL_CONNECTOR_REGISTRY, "individual")


def list_location_source_types():
    """source_types whose connector supports location imports."""
    return _list_for_kind(LOCATION_CONNECTOR_REGISTRY, "location")


def _list_for_kind(registry, kind):
    source_types = set(MsrEtlConfig.sources or {}) | {DEFAULT_SOURCE_TYPE}
    return sorted(
        source_type
        for source_type in source_types
        if get_connector(source_type) in registry and _supports_kind(source_type, kind)
    )


def source_enabled(source_type=None):
    # "enabled": false turns a source off, e.g. the default ubr source on an instance without MSR
    return MsrEtlConfig.get_source_config(source_type or DEFAULT_SOURCE_TYPE).get("enabled", True) is not False


def _supports_kind(source_type, kind):
    config = MsrEtlConfig.get_source_config(source_type)
    return source_enabled(source_type) and config.get("kind", "both") in (kind, "both")


def individual_sink_class(source_type=None):
    """The sink a source's individual records go to: its connector's own, else IndividualImportSink."""
    from django.utils.module_loading import import_string
    from msr_etl.sinks import IndividualImportSink

    path = _INDIVIDUAL_SINKS.get(get_connector(source_type))
    return import_string(path) if path else IndividualImportSink
