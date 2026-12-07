from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate

from msr_etl.apps import MsrEtlConfig
from msr_etl.gql_mutations import (
    MsrEtlServiceMutation,
    SaveMsrUbrIndividualsMutation,
    ScheduleMsrUbrIndividualsImportMutation,
)
from msr_etl.schema import Query
from msr_etl.services import UBRIndividualService
from msr_etl.views import (
    FORM_NUMBER_CONNECTOR,
    _UPLOAD_HANDLERS,
    upload_import_file,
)


class SourceDiscoveryAccessTest(SimpleTestCase):
    def setUp(self):
        self.info = SimpleNamespace(
            context=SimpleNamespace(user=MagicMock())
        )
        self.info.context.user.has_perms.return_value = True

    @patch("msr_etl.schema.list_location_source_types", return_value=["ubr"])
    @patch(
        "msr_etl.schema.list_individual_source_types",
        return_value=["sctp", "pwp"],
    )
    @patch(
        "msr_etl.schema.filter_accessible_individual_source_types",
        return_value=["sctp"],
    )
    def test_discovery_filters_only_individual_sources(
        self,
        filter_sources,
        _individual_sources,
        _location_sources,
    ):
        with patch.object(
            MsrEtlConfig,
            "sources",
            {
                "sctp": {"connector": "msr_form_numbers"},
                "pwp": {"connector": "openimis_gql"},
                "ubr": {"connector": "msr_api"},
            },
        ):
            result = Query.resolve_msr_etl_source_types(None, self.info)

        filter_sources.assert_called_once_with(
            self.info.context.user,
            ["sctp", "pwp"],
        )
        self.assertEqual(
            [source.value for source in result.individual_source_types],
            ["sctp"],
        )
        self.assertEqual(
            [source.value for source in result.location_source_types],
            ["ubr"],
        )


class IndividualUploadAccessTest(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = MagicMock()
        self.user.is_authenticated = True
        self.user.has_perms.return_value = True

    def _post(self):
        request = self.factory.post(
            "/api/msr_etl/form_number_upload/",
            {
                "source_type": "sctp",
                "file": SimpleUploadedFile(
                    "sctp.csv",
                    b"form_number\n101\n",
                ),
            },
            format="multipart",
        )
        force_authenticate(request, user=self.user)
        return upload_import_file(request)

    @patch.object(
        MsrEtlConfig,
        "sources",
        {"sctp": {"connector": "msr_form_numbers", "kind": "individual"}},
    )
    @patch(
        "msr_etl.views.require_individual_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_unauthorized_upload_is_rejected_before_storage(
        self,
        require_access,
    ):
        store_upload = MagicMock(return_value=Response({"success": True}))
        with patch.dict(
            _UPLOAD_HANDLERS,
            {FORM_NUMBER_CONNECTOR: store_upload},
        ):
            response = self._post()

        self.assertEqual(response.status_code, 403)
        require_access.assert_called_once_with(self.user, "sctp")
        store_upload.assert_not_called()

    @patch.object(
        MsrEtlConfig,
        "sources",
        {"sctp": {"connector": "msr_form_numbers", "kind": "individual"}},
    )
    @patch("msr_etl.views.require_individual_source_access")
    def test_authorized_upload_reaches_existing_storage_handler(
        self,
        require_access,
    ):
        store_upload = MagicMock(return_value=Response({"success": True}))
        with patch.dict(
            _UPLOAD_HANDLERS,
            {FORM_NUMBER_CONNECTOR: store_upload},
        ):
            response = self._post()

        self.assertEqual(response.status_code, 200)
        require_access.assert_called_once_with(self.user, "sctp")
        store_upload.assert_called_once()


class IndividualSchedulingAccessTest(SimpleTestCase):
    def setUp(self):
        self.user = MagicMock()
        self.user.id = 1
        self.user.has_perms.return_value = True

    @patch("msr_etl.gql_mutations.run_as_scheduled_job")
    @patch("msr_etl.gql_mutations.get_connector", return_value="msr_api")
    @patch("msr_etl.gql_mutations.UBRIndividualService")
    @patch(
        "msr_etl.gql_mutations.build_schedule_service_kwargs",
        return_value={"source_type": "sctp", "upload_id": "upload-id"},
    )
    @patch("msr_etl.gql_mutations.require_individual_source_access")
    def test_access_is_revalidated_for_each_scheduling_request(
        self,
        require_access,
        _build_kwargs,
        _service,
        _connector,
        dispatch,
    ):
        require_access.side_effect = [
            None,
            PermissionDenied("Benefit Plan access is required."),
        ]

        allowed = ScheduleMsrUbrIndividualsImportMutation.async_mutate(
            self.user,
            source_type="sctp",
            filters={"upload_id": "upload-id"},
        )
        revoked = ScheduleMsrUbrIndividualsImportMutation.async_mutate(
            self.user,
            source_type="sctp",
            filters={"upload_id": "upload-id"},
        )

        self.assertIsNone(allowed)
        self.assertEqual(len(revoked), 1)
        self.assertEqual(require_access.call_count, 2)
        dispatch.assert_called_once()

    @patch("msr_etl.gql_mutations.run_as_scheduled_job")
    @patch("msr_etl.gql_mutations.get_connector", return_value="msr_api")
    @patch("msr_etl.gql_mutations.UBRIndividualService")
    @patch(
        "msr_etl.gql_mutations.build_schedule_service_kwargs",
        return_value={},
    )
    @patch("msr_etl.gql_mutations.require_individual_source_access")
    def test_default_source_identity_is_persisted_in_job_params(
        self,
        _require_access,
        _build_kwargs,
        _service,
        _connector,
        dispatch,
    ):
        result = ScheduleMsrUbrIndividualsImportMutation.async_mutate(
            self.user,
        )

        self.assertIsNone(result)
        self.assertEqual(
            dispatch.call_args.kwargs["params"]["source_type"],
            "ubr",
        )

    @patch("msr_etl.gql_mutations.run_as_scheduled_job")
    @patch(
        "msr_etl.gql_mutations.UBRIndividualService",
        side_effect=ValueError(
            "Upload pwp-upload not found for source 'sctp'"
        ),
    )
    @patch(
        "msr_etl.gql_mutations.build_schedule_service_kwargs",
        return_value={"source_type": "sctp", "upload_id": "pwp-upload"},
    )
    @patch("msr_etl.gql_mutations.require_individual_source_access")
    def test_cross_source_upload_id_is_rejected_before_dispatch(
        self,
        _require_access,
        _build_kwargs,
        _service,
        dispatch,
    ):
        result = ScheduleMsrUbrIndividualsImportMutation.async_mutate(
            self.user,
            source_type="sctp",
            filters={"upload_id": "pwp-upload"},
        )

        self.assertEqual(len(result), 1)
        self.assertIn("not found for source 'sctp'", result[0]["detail"])
        dispatch.assert_not_called()


class LegacyIndividualAccessTest(SimpleTestCase):
    def setUp(self):
        self.user = MagicMock()
        self.user.id = 1
        self.user.has_perms.return_value = True
        self.info = SimpleNamespace(
            context=SimpleNamespace(user=self.user)
        )

    @patch("msr_etl.schema.UBRIndividualSource")
    @patch(
        "msr_etl.schema.require_individual_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_legacy_fetch_is_rejected_before_remote_access(
        self,
        require_access,
        source,
    ):
        with self.assertRaises(PermissionDenied):
            Query.resolve_msr_ubr_individuals(
                None,
                self.info,
                district="101",
                ta="10101",
            )

        require_access.assert_called_once_with(self.user, "ubr")
        source.assert_not_called()

    @patch("msr_etl.gql_mutations.IndividualImportSink")
    @patch("msr_etl.gql_mutations.UBRIndividualAdapter")
    @patch(
        "msr_etl.gql_mutations.require_individual_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_legacy_save_is_rejected_before_transformation(
        self,
        require_access,
        adapter,
        sink,
    ):
        result = SaveMsrUbrIndividualsMutation.async_mutate(
            self.user,
            individuals=[{"form_number": "101"}],
        )

        self.assertEqual(len(result), 1)
        require_access.assert_called_once_with(self.user, "ubr")
        adapter.assert_not_called()
        sink.assert_not_called()

    @patch("msr_etl.gql_mutations.get_class_by_name")
    @patch(
        "msr_etl.gql_mutations.require_individual_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_legacy_generic_individual_service_is_authorized(
        self,
        require_access,
        get_service,
    ):
        get_service.return_value = UBRIndividualService

        result = MsrEtlServiceMutation.async_mutate(
            self.user,
            name_of_service="UBRIndividualService",
            source_type="sctp",
            district="101",
        )

        self.assertEqual(len(result), 1)
        require_access.assert_called_once_with(self.user, "sctp")
        self.assertIn("Benefit Plan access", result[0]["detail"])
