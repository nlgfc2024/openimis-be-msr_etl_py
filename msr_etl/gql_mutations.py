import inspect

import graphene as graphene
from graphene.types.generic import GenericScalar

from django.utils.translation import gettext as _
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError

from msr_etl.adapters import UBRIndividualAdapter, UBRLocationAdapter
from msr_etl.utils import (
    get_class_by_name,
    get_timestamped_batch_identifier,
    MSR_ETL_CLASS,
)
from msr_etl.apps import MsrEtlConfig
from core.gql.gql_mutations.base_mutation import BaseMutation
from core.schema import OpenIMISMutation
from msr_etl.sinks import IndividualImportSink, LocationImportSink
from msr_etl.services import UBRIndividualService, UBRLocationService
from msr_etl import kobo_runs
from msr_etl.source_registry import DEFAULT_SOURCE_TYPE, get_connector
from msr_etl.source_access import require_individual_source_access
from core.services import run_as_scheduled_job


LOCATION_FILTER_KEYS: tuple[str, ...] = ("district", "ta", "gvh", "village")
RESERVED_FILTER_KEYS: set[str] = {"user", "source", "adapter", "sink", "source_type"}


def build_schedule_service_kwargs(service_class, kind, data):
    """Service kwargs for a schedule mutation: only filters named in the
    source's filter_schema for this kind are accepted."""
    source_type = data.get("source_type")
    filters = data.get("filters") or {}
    if not isinstance(filters, dict):
        raise ValidationError("filters must be an object")

    config = MsrEtlConfig.get_source_config(source_type or DEFAULT_SOURCE_TYPE)
    allowed = set()
    for field in (config.get("filter_schema") or {}).get(kind) or []:
        if field.get("type") == "location":
            allowed.update(LOCATION_FILTER_KEYS)
        elif field.get("name"):
            allowed.add(field["name"])
    allowed -= RESERVED_FILTER_KEYS

    unsupported = sorted(set(filters) - allowed)
    if unsupported:
        raise ValidationError(f"Unsupported filters for source_type '{source_type or DEFAULT_SOURCE_TYPE}': "
                              f"{', '.join(unsupported)}")

    return MsrEtlServiceMutation._get_supported_service_kwargs(
        service_class, {**filters, "source_type": source_type},
    )


class MsrEtlServiceMutation(BaseMutation):
    """
    Mutation to execute the ETLService
    """
    _mutation_class = "MsrEtlServiceMutation"
    _mutation_module = "msr_etl"

    class Input(OpenIMISMutation.Input):
        name_of_service = graphene.String(required=True)
        source_type = graphene.String(required=False)
        district = graphene.String(required=False)
        ta = graphene.String(required=False)
        gvh = graphene.String(required=False)
        village = graphene.String(required=False)
        lower_percentile_category = graphene.Int(required=False)
        upper_percentile_category = graphene.Int(required=False)
        wealth_quintiles = graphene.List(graphene.Int, required=False)
        classification = graphene.List(graphene.Int, required=False)
        gender = graphene.String(required=False)
        minAge = graphene.Int(required=False)
        maxAge = graphene.Int(required=False)
        has_labour = graphene.Boolean(required=False)
        labour_constrained = graphene.Boolean(required=False)
        excluded_programme_codes = graphene.List(graphene.String, required=False)
        household_head_gender = graphene.Int(required=False)

    @classmethod
    def _validate_mutation(cls, user, **data):
        if type(user) is AnonymousUser or not user.id or not user.has_perms(
                MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms):
            raise ValidationError("mutation.authentication_required")

    @classmethod
    def _mutate(cls, user, **data):
        try:
            data.pop('client_mutation_id', None)
            data.pop('client_mutation_label', None)
            name_of_service = data.pop('name_of_service', None)
            if not name_of_service:
                return [{
                    'message': "msr_etl.mutation.failed_to_execute_etl_service",
                    'detail': _('There is no ETL service with provided name')
                }]

            etl_service_class = get_class_by_name(MSR_ETL_CLASS, name_of_service)
            if etl_service_class and issubclass(
                etl_service_class,
                UBRIndividualService,
            ):
                require_individual_source_access(
                    user,
                    data.get("source_type"),
                )
            service_kwargs = cls._get_supported_service_kwargs(etl_service_class, data)

            # Instantiate and execute the ETL service
            etl_service = etl_service_class(user, **service_kwargs)
            result = etl_service.execute()

            if result['success']:
                return None
            else:
                return [{
                    'message': result['message'],
                    'detail': result['detail']
                }]
        except Exception as exc:
            return [{
                'message': "msr_etl.mutation.failed_to_execute_etl_service",
                'detail': str(exc)
            }]

    @staticmethod
    def _get_supported_service_kwargs(etl_service_class, data):
        service_signature = inspect.signature(etl_service_class.__init__)
        supported_params = service_signature.parameters
        return {
            key: value
            for key, value in data.items()
            if value is not None and key in supported_params
        }


class ScheduleMsrUbrIndividualsImportMutation(BaseMutation):
    """
    Mutation to schedule a background job that fetches filtered UBR household
    records and submits them into the openIMIS Individual import workflow.
    Validates inputs and returns immediately; the UBR fetch happens in the job.
    """
    _mutation_class = "ScheduleMsrUbrIndividualsImportMutation"
    _mutation_module = "msr_etl"

    class Input(OpenIMISMutation.Input):
        source_type = graphene.String(required=False)
        filters = GenericScalar(required=False)

    @classmethod
    def _validate_mutation(cls, user, **data):
        if type(user) is AnonymousUser or not user.id or not user.has_perms(
                MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms):
            raise ValidationError("mutation.authentication_required")
        require_individual_source_access(user, data.get("source_type"))

    @classmethod
    def _mutate(cls, user, **data):
        try:
            client_mutation_id = data.pop('client_mutation_id', None)
            data.pop('client_mutation_label', None)
            service_kwargs = build_schedule_service_kwargs(UBRIndividualService, "individual", data)
            # Job history authorization must not infer the configured default.
            # Persist the resolved source identity for every new individual job.
            service_kwargs["source_type"] = (
                service_kwargs.get("source_type") or DEFAULT_SOURCE_TYPE
            )
            # constructed only to validate inputs (district/ta/gvh) - no UBR call yet
            UBRIndividualService(user, **service_kwargs)

            if get_connector(service_kwargs.get("source_type")) == kobo_runs.KOBO_CONNECTOR:
                # One run at a time per Kobo source, whoever starts it
                kobo_runs.start_import(service_kwargs["source_type"], user=user,
                                       client_mutation_id=client_mutation_id)
                return None
            run_as_scheduled_job(
                "msr_etl.jobs.run_ubr_individuals_import",
                module="msr_etl",
                job_type="ubr_individuals_import",
                user=user,
                params=service_kwargs,
                client_mutation_id=client_mutation_id,
            )
            return None
        except Exception as exc:
            return [{
                'message': "msr_etl.mutation.failed_to_schedule_ubr_individuals_import",
                'detail': str(exc),
            }]


class SaveMsrUbrIndividualsMutation(BaseMutation):
    """
    Mutation to save selected UBR household records into the openIMIS Individual module.
    """
    _mutation_class = "SaveMsrUbrIndividualsMutation"
    _mutation_module = "msr_etl"

    class Input(OpenIMISMutation.Input):
        individuals = graphene.List(GenericScalar, required=True)
        batch_identifier = graphene.String(required=False)

    @classmethod
    def _validate_mutation(cls, user, **data):
        cls._validate_user(user)
        if not data.get("individuals"):
            raise ValidationError("msr_etl.mutation.individuals_required")
        require_individual_source_access(user, DEFAULT_SOURCE_TYPE)

    @classmethod
    def _mutate(cls, user, **data):
        try:
            individuals = data.get("individuals") or []
            batch_identifier = data.get("batch_identifier") or get_timestamped_batch_identifier("msr_individuals_")
            transformed_individuals = UBRIndividualAdapter().transform(individuals)
            IndividualImportSink(user).push(transformed_individuals, batch_identifier)
            return None
        except Exception as exc:
            return [{
                'message': "msr_etl.mutation.failed_to_save_individuals",
                'detail': str(exc),
            }]

    @staticmethod
    def _validate_user(user):
        if type(user) is AnonymousUser or not user.id or not user.has_perms(
                MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms):
            raise ValidationError("mutation.authentication_required")


class SaveMsrUbrLocationsMutation(BaseMutation):
    """
    Mutation to save selected UBR geo-location batches into the openIMIS Location module.
    """
    _mutation_class = "SaveMsrUbrLocationsMutation"
    _mutation_module = "msr_etl"

    class Input(OpenIMISMutation.Input):
        location_batches = graphene.List(GenericScalar, required=True)
        batch_identifier = graphene.String(required=False)

    @classmethod
    def _validate_mutation(cls, user, **data):
        cls._validate_user(user)
        if not data.get("location_batches"):
            raise ValidationError("msr_etl.mutation.location_batches_required")

    @classmethod
    def _mutate(cls, user, **data):
        try:
            location_batches = data.get("location_batches") or []
            batch_identifier = data.get("batch_identifier") or get_timestamped_batch_identifier("msr_locations_")
            adapter = UBRLocationAdapter()
            sink = LocationImportSink(user)

            for batch in location_batches:
                normalized_batch = cls._normalize_location_batch(batch)
                transformed_locations = adapter.transform(normalized_batch)
                sink.push(transformed_locations, batch_identifier)
            return None
        except Exception as exc:
            return [{
                'message': "msr_etl.mutation.failed_to_save_locations",
                'detail': str(exc),
            }]

    @staticmethod
    def _normalize_location_batch(batch):
        return {
            "data_type": batch.get("data_type") or batch.get("dataType"),
            "data": batch.get("data") or batch.get("locations") or [],
        }

    @staticmethod
    def _validate_user(user):
        if type(user) is AnonymousUser or not user.id or not user.has_perms(
                MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms):
            raise ValidationError("mutation.authentication_required")


class ScheduleMsrUbrLocationsImportMutation(BaseMutation):
    """Schedules a background job that imports UBR locations, optionally
    scoped to a district/ta/gvh/village; unscoped runs the full country."""

    _mutation_class = "ScheduleMsrUbrLocationsImportMutation"
    _mutation_module = "msr_etl"

    class Input(OpenIMISMutation.Input):
        source_type = graphene.String(required=False)
        filters = GenericScalar(required=False)

    @classmethod
    def _validate_mutation(cls, user, **data):
        if type(user) is AnonymousUser or not user.id or not user.has_perms(
                MsrEtlConfig.gql_mutation_execute_msr_etl_rule_perms):
            raise ValidationError("mutation.authentication_required")

    @classmethod
    def _mutate(cls, user, **data):
        try:
            client_mutation_id = data.pop('client_mutation_id', None)
            data.pop('client_mutation_label', None)
            service_kwargs = build_schedule_service_kwargs(UBRLocationService, "location", data)
            # constructed only to validate inputs (e.g. gvh without ta) - no UBR call yet
            UBRLocationService(user, **service_kwargs)

            run_as_scheduled_job(
                "msr_etl.jobs.run_ubr_locations_import",
                module="msr_etl",
                job_type="ubr_locations_import",
                user=user,
                params=service_kwargs,
                client_mutation_id=client_mutation_id,
            )
            return None
        except Exception as exc:
            return [{
                'message': "msr_etl.mutation.failed_to_schedule_ubr_locations_import",
                'detail': str(exc),
            }]
