"""Benefit Plan authorization for individual ETL data sources.

This module only adapts an ETL ``source_type`` to the shared Social Protection
authorization service.  Assignment, superuser, all-plan, and feature-switch
semantics remain owned by ``social_protection.benefit_plan_access``.
"""

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured, PermissionDenied

from msr_etl.source_registry import DEFAULT_SOURCE_TYPE


def _shared_access_helpers():
    """Load the optional Social Protection authorization service lazily."""
    if not apps.is_installed("social_protection"):
        return None
    try:
        from social_protection.benefit_plan_access import (
            benefit_plan_access_control_enabled,
            require_benefit_plan_access,
        )
    except ImportError as exc:
        raise ImproperlyConfigured(
            "Benefit Plan source access is enabled, but the shared Social "
            "Protection authorization service is unavailable."
        ) from exc
    return benefit_plan_access_control_enabled, require_benefit_plan_access


def benefit_plan_access_control_enabled():
    """Return the shared feature state.

    Social Protection being absent is equivalent to the feature being off.
    """
    helpers = _shared_access_helpers()
    return bool(helpers and helpers[0]())


def _source_type(source_type):
    return source_type or DEFAULT_SOURCE_TYPE


def get_source_benefit_plan_ids(source_type):
    """Return active Benefit Plan IDs mapped to an ETL source.

    ``BenefitPlan.json_ext.data_source`` stores the same key used by the ETL
    ``sources`` configuration.  Soft-deleted plans do not participate in the
    source's authorization boundary.
    """
    if not apps.is_installed("social_protection"):
        return []
    from social_protection.models import BenefitPlan

    return list(
        BenefitPlan.objects.filter(
            is_deleted=False,
            json_ext__data_source=_source_type(source_type),
        )
        .order_by("id")
        .values_list("id", flat=True)
    )


def require_individual_source_access(user, source_type):
    """Require access to every active Benefit Plan using ``source_type``.

    Requiring every mapped plan is intentional: an individual import can
    affect records consumed by every plan sharing its source.  An enabled
    feature rejects unmapped sources even for assignment-bypass users, because
    there is no Benefit Plan authorization boundary to evaluate.
    """
    source_type = _source_type(source_type)
    helpers = _shared_access_helpers()
    if helpers is None or not helpers[0]():
        return source_type

    plan_ids = get_source_benefit_plan_ids(source_type)
    if not plan_ids:
        raise PermissionDenied(
            f"Individual data source '{source_type}' is not mapped to an "
            "active Benefit Plan."
        )

    require_benefit_plan_access = helpers[1]
    for plan_id in plan_ids:
        require_benefit_plan_access(user, plan_id)
    return source_type


def can_access_individual_source(user, source_type):
    """Return whether ``user`` may use an individual ETL source."""
    try:
        require_individual_source_access(user, source_type)
    except PermissionDenied:
        return False
    return True


def filter_accessible_individual_source_types(user, source_types):
    """Return sources whose complete Benefit Plan boundary is accessible."""
    if not benefit_plan_access_control_enabled():
        return list(source_types)
    return [
        source_type
        for source_type in source_types
        if can_access_individual_source(user, source_type)
    ]
