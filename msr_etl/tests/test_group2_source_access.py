from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate

from core.models import AsyncJob
from core.services import execute_async_job
from core.test_helpers import create_test_technical_user
from msr_etl.apps import MsrEtlConfig
from msr_etl.gql_mutations import (
    MsrEtlServiceMutation,
    SaveMsrUbrIndividualsMutation,
    ScheduleMsrUbrIndividualsImportMutation,
)
from msr_etl.job_access import require_job_owner_source_access
from msr_etl.jobs import run_ubr_individuals_import
from msr_etl.models import MsrEtlSyncUnit
from msr_etl.scheduled_tasks import sweep_sync_units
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


class BackgroundJobOwnerAccessTest(SimpleTestCase):
    def setUp(self):
        self.user = MagicMock(username="programme-user")
        self.job = SimpleNamespace(
            id="11111111-1111-1111-1111-111111111111",
            module="msr_etl",
            job_type="ubr_individuals_import",
            user_id=1,
            user=self.user,
            params={"source_type": "sctp"},
        )
        # CI runs with the access switch off; turn it on so each test reaches the source check
        access_switch = patch(
            "msr_etl.job_access.benefit_plan_access_control_enabled",
            return_value=True,
        )
        access_switch.start()
        self.addCleanup(access_switch.stop)

    @patch("msr_etl.job_access.require_individual_source_access")
    def test_job_owner_access_is_revalidated_from_persisted_source(
        self,
        require_access,
    ):
        require_job_owner_source_access(self.job)

        require_access.assert_called_once_with(self.user, "sctp")

    @patch("msr_etl.job_access.require_individual_source_access")
    def test_trusted_system_job_without_owner_keeps_existing_behaviour(
        self,
        require_access,
    ):
        self.job.user_id = None
        self.job.user = None

        require_job_owner_source_access(self.job)

        require_access.assert_not_called()

    @patch(
        "msr_etl.job_access.benefit_plan_access_control_enabled",
        return_value=False,
    )
    @patch("msr_etl.job_access._historical_unit_sources", return_value={})
    @patch("msr_etl.job_access.require_individual_source_access")
    def test_feature_disabled_keeps_unresolved_historical_job_behaviour(
        self,
        require_access,
        _historical_sources,
        _feature_enabled,
    ):
        self.job.params = {}

        require_job_owner_source_access(self.job)

        require_access.assert_not_called()

    @patch("msr_etl.job_access.require_individual_source_access")
    def test_scheduled_umep_import_user_remains_trusted(
        self,
        require_access,
    ):
        self.job.params = {"source_type": "umep"}
        self.user.username = "scheduled-importer"

        with patch.object(
            MsrEtlConfig,
            "sink_import_username",
            "scheduled-importer",
        ):
            require_job_owner_source_access(self.job)

        require_access.assert_not_called()

    @patch("msr_etl.job_access.require_individual_source_access")
    def test_location_job_is_not_subject_to_individual_source_gate(
        self,
        require_access,
    ):
        self.job.job_type = "ubr_locations_import"

        require_job_owner_source_access(self.job)

        require_access.assert_not_called()

    @patch("msr_etl.jobs.UBRIndividualService")
    @patch(
        "msr_etl.jobs.require_job_owner_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_revoked_access_stops_before_source_construction(
        self,
        require_access,
        service,
    ):
        reporter = MagicMock()
        reporter.job = self.job

        with self.assertRaises(PermissionDenied):
            run_ubr_individuals_import(reporter, source_type="sctp")

        require_access.assert_called_once_with(self.job, "sctp")
        service.assert_not_called()


class BackgroundJobRevocationTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = create_test_technical_user(
            username="group2-background-owner"
        )

    def _job(self, **kwargs):
        defaults = {
            "module": "msr_etl",
            "job_type": "ubr_individuals_import",
            "task": "msr_etl.jobs.run_ubr_individuals_import",
            "user": self.user,
            "params": {"source_type": "sctp"},
        }
        defaults.update(kwargs)
        return AsyncJob.objects.create(**defaults)

    @patch("msr_etl.jobs.UBRIndividualService")
    @patch(
        "msr_etl.jobs.require_job_owner_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_revoked_job_fails_without_importing_records(
        self,
        _require_access,
        service,
    ):
        job = self._job(status=AsyncJob.Status.QUEUED)

        execute_async_job(str(job.id))

        job.refresh_from_db()
        self.assertEqual(job.status, AsyncJob.Status.FAILED)
        self.assertIn("Benefit Plan access", job.error)
        service.assert_not_called()
        self.assertFalse(
            MsrEtlSyncUnit.objects.filter(job_uuid=job.id).exists()
        )

    @patch("msr_etl.scheduled_tasks.sync_staged_units")
    @patch("msr_etl.scheduled_tasks.requeue_retryable_failed_units")
    @patch(
        "msr_etl.scheduled_tasks.require_job_owner_source_access",
        side_effect=PermissionDenied("Benefit Plan access is required."),
    )
    def test_orphan_recovery_stops_revoked_job_without_retrying(
        self,
        require_access,
        requeue,
        sync,
    ):
        job = self._job(
            status=AsyncJob.Status.RUNNING,
            total=1,
            processed=0,
        )
        unit = MsrEtlSyncUnit.objects.create(
            job_uuid=job.id,
            source_type="sctp",
            kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
            unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
            unit_code="101",
            stage_status=MsrEtlSyncUnit.Status.STAGED,
            sync_status=MsrEtlSyncUnit.Status.FAILED,
            attempts=1,
        )
        AsyncJob.objects.filter(id=job.id).update(
            updated_at=timezone.now() - timedelta(minutes=15)
        )

        sweep_sync_units()
        sweep_sync_units()

        job.refresh_from_db()
        unit.refresh_from_db()
        self.assertEqual(job.status, AsyncJob.Status.FAILED)
        self.assertIn("Benefit Plan access", job.error)
        self.assertEqual(unit.sync_status, MsrEtlSyncUnit.Status.FAILED)
        self.assertEqual(require_access.call_count, 1)
        requeue.assert_not_called()
        sync.assert_not_called()
