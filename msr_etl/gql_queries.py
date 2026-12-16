import graphene
from graphene.types.generic import GenericScalar


class MsrEtlServiceGQLType(graphene.ObjectType):
    name_of_service = graphene.String()


class MsrEtlServicesListGQLType(graphene.ObjectType):
    etl_services = graphene.List(MsrEtlServiceGQLType)


class MsrEtlSourceTypeGQLType(graphene.ObjectType):
    value = graphene.String()
    # label names the programme (display_name); source_name the system the data comes from, for messages
    label = graphene.String()
    source_name = graphene.String()
    # How the source is read (e.g. kobo), so the UI can show connector-specific screens
    connector = graphene.String()
    filter_schema = GenericScalar()


class MsrEtlFilterOptionGQLType(graphene.ObjectType):
    value = graphene.String()
    label = graphene.String()


class MsrEtlSourceTypesGQLType(graphene.ObjectType):
    individual_source_types = graphene.List(MsrEtlSourceTypeGQLType)
    location_source_types = graphene.List(MsrEtlSourceTypeGQLType)


class MsrUbrIndividualsGQLType(graphene.ObjectType):
    individuals = graphene.List(GenericScalar)
    count = graphene.Int()
    district = graphene.String()
    ta = graphene.String()
    village = graphene.String()


class MsrUbrLocationBatchGQLType(graphene.ObjectType):
    data_type = graphene.String()
    locations = graphene.List(GenericScalar)
    count = graphene.Int()


class MsrUbrLocationsGQLType(graphene.ObjectType):
    batches = graphene.List(MsrUbrLocationBatchGQLType)
    count = graphene.Int()


class MsrEtlSyncUnitGQLType(graphene.ObjectType):
    # raw_payload is intentionally never projected
    id = graphene.Int()
    unit_type = graphene.String()
    unit_code = graphene.String()
    stage_status = graphene.String()
    sync_status = graphene.String()
    record_count = graphene.Int()
    error_detail = graphene.String()
    attempts = graphene.Int()
    created_at = graphene.DateTime()
    updated_at = graphene.DateTime()


class MsrEtlSyncUnitsGQLType(graphene.ObjectType):
    units = graphene.List(MsrEtlSyncUnitGQLType)
    count = graphene.Int()
    total_count = graphene.Int()


class KoboApplicationGQLType(graphene.ObjectType):
    """One Kobo application of an individual, laid out as the form it was filled in on."""
    id = graphene.String()
    kobo_id = graphene.Int()
    status = graphene.String()
    reason = graphene.String()
    submitted_at = graphene.DateTime()
    form_version = graphene.String()
    # [{"label", "fields": [{"name", "label", "value"}]}]
    sections = GenericScalar()


class ApplicantDocumentGQLType(graphene.ObjectType):
    """A file an applicant attached in Kobo, as the MIS holds it."""
    id = graphene.String()
    kobo_id = graphene.Int()
    document_type = graphene.String()
    # The form's question for it
    label = graphene.String()
    filename = graphene.String()
    mimetype = graphene.String()
    size = graphene.Int()
    status = graphene.String()
    stored_at = graphene.DateTime()
    # Relative to the API root, for a user with the applicant document right
    url = graphene.String()
    # A spreadsheet's rows, for showing it in the page as a table
    table_url = graphene.String()
    can_open = graphene.Boolean()


class KoboSubmissionGQLType(graphene.ObjectType):
    """A Kobo submission and its outcome, for reviewing it."""
    id = graphene.String()
    source_type = graphene.String()
    kobo_id = graphene.Int()
    submitted_at = graphene.DateTime()
    status = graphene.String()
    reason = graphene.String()
    national_id = graphene.String()
    first_name = graphene.String()
    last_name = graphene.String()
    individual_id = graphene.String()
    # Held only: [{"field", "label", "mis", "applied", "differs"}], the MIS side as the record is now
    comparison = GenericScalar()
    documents = graphene.Int()
    documents_stored = graphene.Int()


class KoboSubmissionsGQLType(graphene.ObjectType):
    items = graphene.List(KoboSubmissionGQLType)
    total_count = graphene.Int()
    # {"submissions": {status: count}, "documents": {status: count}}, over the filtered sources and search
    summary = GenericScalar()
