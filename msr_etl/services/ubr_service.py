import inspect

from msr_etl.adapters import DataAdapter
from msr_etl.services.base import MsrETLService
from msr_etl.sinks import DataSink, IndividualImportSink, LocationImportSink
from msr_etl.source_registry import (
    DEFAULT_SOURCE_TYPE,
    get_connector,
    individual_sink_class,
    resolve_individual_source,
    resolve_location_source,
    location_sink_class,
)
from msr_etl.sources import DataSource
from core.models import User


def _build_source(source_cls, source_type, defaults=None, filters=None):
    """Construct a connector's source. Service defaults it doesn't take are left
    out; a filter the user sent that it doesn't take is an error, never dropped."""
    accepted = inspect.signature(source_cls.__init__).parameters
    filters = {key: value for key, value in (filters or {}).items() if value is not None}
    unsupported = sorted(key for key in filters if key not in accepted)
    if unsupported:
        raise ValueError(f"Source '{source_type}' does not support filters: {', '.join(unsupported)}")
    kwargs = {key: value for key, value in (defaults or {}).items() if key in accepted}
    return source_cls(source_type=source_type, **kwargs, **filters)


class UBRIndividualService(MsrETLService):

    def __init__(self,
                 user: User,
                 source_type: str = None,
                 district: str = None,
                 ta: str = None,
                 gvh: str = None,
                 village: str = None,
                 lower_percentile_category: int = None,
                 upper_percentile_category: int = None,
                 wealth_quintiles: list = None,
                 classification: list = None,
                 gender: str = None,
                 minAge: int = None,
                 maxAge: int = None,
                 has_labour: bool = None,
                 labour_constrained: bool = None,
                 excluded_programme_codes: list = None,
                 household_head_gender: int = None,
                 upload_id: str = None,
                 source: DataSource = None,
                 adapter: DataAdapter = None,
                 sink: DataSink = None):
        # Area pulls need a district (without one MSR is queried everywhere); file imports name households,
        # and a Kobo import takes whatever was submitted
        if get_connector(source_type) != "kobo" and not district and not upload_id:
            raise ValueError("district is required for UBR household imports")
        if village and not gvh:
            raise ValueError("gvh is required when village is provided")

        percentile_filter = {}
        percentile_default = {}
        if lower_percentile_category is not None or upper_percentile_category is not None:
            lower = 0 if lower_percentile_category is None else lower_percentile_category
            upper = 100 if upper_percentile_category is None else upper_percentile_category
            percentile_filter["pmt_percentile_range"] = range(lower, upper + 1)
        else:
            percentile_default["pmt_percentile_range"] = range(0, 11)

        source_cls, adapter_cls = resolve_individual_source(source_type)
        resolved_source_type = source_type or DEFAULT_SOURCE_TYPE

        super().__init__(
            source=source or _build_source(
                source_cls,
                resolved_source_type,
                defaults=percentile_default,
                filters={
                    "district": district,
                    "ta": ta,
                    "gvh": gvh,
                    "village": village,
                    **percentile_filter,
                    "wealth_quintiles": wealth_quintiles,
                    "classification": classification,
                    "gender": gender,
                    "min_age": minAge,
                    "max_age": maxAge,
                    "has_labour": has_labour,
                    "labour_constrained": labour_constrained,
                    "excluded_programme_codes": excluded_programme_codes,
                    "household_head_gender": household_head_gender,
                    "upload_id": upload_id,
                },
            ),
            adapter=adapter or adapter_cls(source_type=resolved_source_type),
            sink=sink or individual_sink_class(resolved_source_type)(user, source_type=resolved_source_type)
        )


class UBRLocationService(MsrETLService):

    def __init__(self,
                 user: User,
                 source_type: str = None,
                 district: str = None,
                 ta: str = None,
                 gvh: str = None,
                 village: str = None,
                 msr_district_id: int = None,
                 district_uuid: str = None,
                 upload_id: str = None,
                 source: DataSource = None,
                 adapter: DataAdapter = None,
                 sink: DataSink = None):
        if village and not gvh:
            raise ValueError("gvh is required when village is provided")
        if gvh and not ta:
            raise ValueError("ta is required when gvh is provided")
        if ta and not district:
            raise ValueError("district is required when ta is provided")

        if district_uuid:
            from msr_etl.geo_access import resolve_district
            from msr_etl.apps import MsrEtlConfig
            from msr_etl.source_registry import get_connector
            if get_connector(source_type) != 'msr_geo_v3':
                raise ValueError('district_uuid is only supported by the geographic source')
            msr_district_id = resolve_district(user, MsrEtlConfig.get_source_config(source_type)['source_instance'], msr_district_id, district_uuid)
        source_cls, adapter_cls = resolve_location_source(source_type)
        resolved_source_type = source_type or DEFAULT_SOURCE_TYPE

        super().__init__(
            source=source or _build_source(
                source_cls, resolved_source_type,
                filters={"district": district, "ta": ta, "gvh": gvh, "village": village,
                         "msr_district_id": msr_district_id, "upload_id": upload_id},
            ),
            adapter=adapter or adapter_cls(source_type=resolved_source_type),
            sink=sink or location_sink_class(resolved_source_type)(user, source_type=resolved_source_type)
        )
