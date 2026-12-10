"""Benefit Plan visibility rules for MSR ETL background jobs."""

from collections import defaultdict

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from msr_etl.apps import MsrEtlConfig
from msr_etl.models import MsrEtlSyncUnit
from msr_etl.source_access import (
    benefit_plan_access_control_enabled,
    can_access_individual_source,
    require_individual_source_access,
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


def has_all_benefit_plans_access(user):
    """Use the shared bypass helper without requiring Social Protection."""
    if not apps.is_installed("social_protection"):
        return False
    from social_protection.benefit_plan_access import (
        has_all_benefit_plans_access as shared_has_all_access,
    )
    return shared_has_all_access(user)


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


def _trusted_system_job(job):
    """Keep unowned and configured import-account jobs trusted."""
    if not job.user_id:
        return True
    import_username = MsrEtlConfig.sink_import_username
    return bool(
        import_username
        and getattr(job.user, "username", None) == import_username
    )


def require_job_owner_source_access(job, source_type=None):
    """Revalidate an individual import against its owner's current access."""
    if job.module != MODULE or job.job_type != INDIVIDUAL_IMPORT_JOB_TYPE:
        return None

    source_type = _metadata_source({"source_type": source_type})
    if source_type is None:
        source_type = _metadata_source(job.params)
    if source_type is None:
        source_type = _historical_unit_sources([job.id]).get(job.id)

    if (
        _trusted_system_job(job)
        or not benefit_plan_access_control_enabled()
    ):
        return source_type
    if source_type is None:
        raise PermissionDenied(
            "Individual import source cannot be authorized."
        )
    return require_individual_source_access(job.user, source_type)


def _persisted_source_values(queryset):
    """Map raw JSON values to normalized reliable source identities."""
    values = queryset.values_list("params__source_type", flat=True).distinct()
    persisted = {}
    for value in values:
        source_type = _metadata_source({"source_type": value})
        if source_type is not None:
            persisted[value] = source_type
    return persisted


def _authorized_historical_job_ids(job_ids, user, access_by_source):
    historical_sources = _historical_unit_sources(job_ids)
    authorized = []
    for job_id, source_type in historical_sources.items():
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

    individual_jobs = queryset.filter(
        module=MODULE,
        job_type=INDIVIDUAL_IMPORT_JOB_TYPE,
    )
    persisted_sources = _persisted_source_values(individual_jobs)
    access_by_source = {}
    authorized_values = []
    for raw_value, source_type in persisted_sources.items():
        if source_type not in access_by_source:
            access_by_source[source_type] = can_access_individual_source(
                user,
                source_type,
            )
        if access_by_source[source_type]:
            authorized_values.append(raw_value)

    # Only jobs outside the reliable persisted-metadata set are historical.
    # A valid unauthorized source can therefore never enter the fallback.
    persisted_job_ids = individual_jobs.filter(
        params__source_type__in=list(persisted_sources),
    ).values("id")
    historical_ids = list(
        individual_jobs.exclude(id__in=persisted_job_ids).values_list(
            "id",
            flat=True,
        )
    )
    authorized_historical_ids = (
        _authorized_historical_job_ids(
            historical_ids,
            user,
            access_by_source,
        )
        if historical_ids
        else []
    )

    individual_job = Q(
        module=MODULE,
        job_type=INDIVIDUAL_IMPORT_JOB_TYPE,
    )
    return queryset.filter(
        ~individual_job
        | Q(params__source_type__in=authorized_values)
        | Q(id__in=authorized_historical_ids)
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
