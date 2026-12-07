"""Benefit Plan visibility rules for MSR ETL background jobs."""

from collections import defaultdict

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from msr_etl.models import MsrEtlSyncUnit
from msr_etl.source_access import (
    benefit_plan_access_control_enabled,
    can_access_individual_source,
)
from social_protection.benefit_plan_access import (
    has_all_benefit_plans_access,
)


MODULE = "msr_etl"
INDIVIDUAL_IMPORT_JOB_TYPE = "ubr_individuals_import"


def _metadata_source(params):
    """Return a persisted source identity only when it is unambiguous."""
    if not isinstance(params, dict):
        return None
    source_type = params.get("source_type")
    if not isinstance(source_type, str) or not source_type.strip():
        return None
    return source_type.strip()


def _historical_unit_sources(job_ids):
    """Resolve old jobs only when all individual units name one source."""
    sources = defaultdict(set)
    rows = MsrEtlSyncUnit.objects.filter(
        job_uuid__in=job_ids,
        kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
    ).values_list("job_uuid", "source_type")
    for job_uuid, source_type in rows:
        if isinstance(source_type, str) and source_type.strip():
            sources[job_uuid].add(source_type)
    return {
        job_uuid: next(iter(source_types))
        for job_uuid, source_types in sources.items()
        if len(source_types) == 1
    }


def _authorized_individual_job_ids(queryset, user):
    jobs = list(
        queryset.filter(
            module=MODULE,
            job_type=INDIVIDUAL_IMPORT_JOB_TYPE,
        ).values_list("id", "params")
    )
    missing_ids = [
        job_id for job_id, params in jobs if not _metadata_source(params)
    ]
    historical_sources = (
        _historical_unit_sources(missing_ids) if missing_ids else {}
    )
    access_by_source = {}
    authorized = []
    for job_id, params in jobs:
        source_type = (
            _metadata_source(params) or historical_sources.get(job_id)
        )
        if source_type is None:
            continue
        if source_type not in access_by_source:
            access_by_source[source_type] = can_access_individual_source(
                user,
                source_type,
            )
        if access_by_source[source_type]:
            authorized.append(job_id)
    return authorized


def filter_visible_async_jobs(queryset, user):
    """Apply source authorization after core's ordinary job visibility."""
    if (
        not benefit_plan_access_control_enabled()
        or has_all_benefit_plans_access(user)
    ):
        return queryset
    authorized_ids = _authorized_individual_job_ids(queryset, user)
    return queryset.filter(
        ~Q(module=MODULE, job_type=INDIVIDUAL_IMPORT_JOB_TYPE)
        | Q(id__in=authorized_ids)
    )


def require_visible_job(info, job_uuid):
    """Resolve a UUID through both core and Benefit Plan job boundaries."""
    from core.models import AsyncJob
    from core.schema import AsyncJobGQLType

    job = AsyncJobGQLType.get_queryset(AsyncJob.objects.all(), info).filter(
        id=job_uuid,
    ).first()
    if job is None:
        raise PermissionDenied("Background job is not accessible.")
    return job


def install_async_job_visibility_filter():
    """Extend core's shared job type with MSR source authorization."""
    from core.schema import AsyncJobGQLType

    if getattr(AsyncJobGQLType, "_msr_etl_source_filter", False):
        return

    core_get_queryset = AsyncJobGQLType.get_queryset

    def get_queryset(cls, queryset, info):
        queryset = core_get_queryset(queryset, info)
        return filter_visible_async_jobs(queryset, info.context.user)

    AsyncJobGQLType.get_queryset = classmethod(get_queryset)
    AsyncJobGQLType._msr_etl_source_filter = True
