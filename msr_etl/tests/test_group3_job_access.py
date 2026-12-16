from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase, TestCase

from core.models import AsyncJob
from core.schema import AsyncJobGQLType
from core.test_helpers import create_test_technical_user
from msr_etl.apps import MsrEtlConfig
from msr_etl.job_access import (
    filter_visible_async_jobs,
    filter_visible_async_jobs_for_info,
    has_all_benefit_plans_access,
    require_visible_job,
)
from msr_etl.models import MsrEtlSyncUnit
from msr_etl.schema import Query


class Group3JobAccessTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = create_test_technical_user(username="group3-job-owner")
        cls.other = create_test_technical_user(username="group3-job-other")
        cls.superuser = create_test_technical_user(
            username="group3-job-superuser",
            super_user=True,
        )

    def setUp(self):
        schema_enabled_patcher = patch(
            "msr_etl.schema.benefit_plan_access_control_enabled",
            return_value=True,
        )
        schema_enabled_patcher.start()
        self.addCleanup(schema_enabled_patcher.stop)

        enabled_patcher = patch(
            "msr_etl.job_access.benefit_plan_access_control_enabled",
            return_value=True,
        )
        source_access_patcher = patch(
            "msr_etl.job_access.can_access_individual_source",
            side_effect=lambda user, source: source == "sctp",
        )
        all_plan_patcher = patch(
            "msr_etl.job_access.has_all_benefit_plans_access",
            return_value=False,
        )
        self.enabled = enabled_patcher.start()
        self.source_access = source_access_patcher.start()
        self.all_plan_access = all_plan_patcher.start()
        self.addCleanup(enabled_patcher.stop)
        self.addCleanup(source_access_patcher.stop)
        self.addCleanup(all_plan_patcher.stop)

    def _job(
        self,
        job_type="ubr_individuals_import",
        params=None,
        user=None,
    ):
        return AsyncJob.objects.create(
            module="msr_etl",
            job_type=job_type,
            task="msr_etl.jobs.import_job",
            user=user or self.owner,
            params=params,
        )

    def _info(self, user=None):
        context = SimpleNamespace(user=user or self.owner)
        return SimpleNamespace(context=context)

    def _filtered(self, user=None):
        queryset = AsyncJob.objects.filter(user=user or self.owner)
        return filter_visible_async_jobs(queryset, user or self.owner)

    def test_authorized_history_excludes_cross_programme_job(self):
        allowed = self._job(params={"source_type": "sctp"})
        self._job(params={"source_type": "pwp"})

        self.owner.has_perms = Mock(return_value=False)
        history = AsyncJobGQLType.get_queryset(
            AsyncJob.objects.all(),
            self._info(),
        )

        self.assertEqual(list(history), [allowed])

    def test_core_visibility_hook_filters_once_after_core_scope(self):
        allowed = self._job(params={"source_type": "sctp"})
        self._job(params={"source_type": "pwp"})

        with patch(
            "msr_etl.job_access.filter_visible_async_jobs_for_info",
            wraps=filter_visible_async_jobs_for_info,
        ) as visibility_filter:
            MsrEtlConfig._register_async_job_visibility_filter()
            history = AsyncJobGQLType.get_queryset(
                AsyncJob.objects.all(),
                self._info(),
            )

        self.addCleanup(MsrEtlConfig._register_async_job_visibility_filter)
        self.assertEqual(list(history), [allowed])
        visibility_filter.assert_called_once()

    def test_direct_uuid_cannot_bypass_source_authorization(self):
        denied = self._job(params={"source_type": "pwp"})

        with self.assertRaises(PermissionDenied):
            require_visible_job(self._info(), denied.id)

    def test_revoked_assignment_affects_existing_job_immediately(self):
        job = self._job(params={"source_type": "sctp"})
        self.assertIn(job, self._filtered())

        self.source_access.side_effect = None
        self.source_access.return_value = False

        self.assertNotIn(job, self._filtered())

    @patch("msr_etl.job_access._historical_unit_sources")
    def test_persisted_source_filtering_is_sql_based(self, historical_sources):
        allowed = self._job(params={"source_type": "sctp"})
        denied = self._job(params={"source_type": "pwp"})

        visible = self._filtered()
        sql = str(visible.query)

        self.assertIn("source_type", sql)
        self.assertIn(allowed, visible)
        self.assertNotIn(denied, visible)
        historical_sources.assert_not_called()

    def test_valid_unauthorized_source_never_uses_historical_fallback(self):
        denied = self._job(params={"source_type": "pwp"})
        MsrEtlSyncUnit.objects.create(
            job_uuid=denied.id,
            source_type="sctp",
            kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
            unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
            unit_code="101",
        )

        self.assertNotIn(denied, self._filtered())

    def test_sync_logs_are_restricted_by_the_parent_job(self):
        denied = self._job(params={"source_type": "pwp"})
        MsrEtlSyncUnit.objects.create(
            job_uuid=denied.id,
            source_type="pwp",
            kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
            unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
            unit_code="101",
        )
        self.owner.has_perms = Mock(return_value=True)

        with self.assertRaises(PermissionDenied):
            Query.resolve_msr_etl_sync_units(
                None,
                self._info(),
                job_uuid=str(denied.id),
            )

    def test_historical_job_without_reliable_source_is_hidden(self):
        unresolved = self._job(params={})

        self.assertNotIn(unresolved, self._filtered())

    def test_historical_job_with_one_unit_source_is_authorized(self):
        historical = self._job(params={})
        MsrEtlSyncUnit.objects.create(
            job_uuid=historical.id,
            source_type="sctp",
            kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
            unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
            unit_code="101",
        )

        self.assertIn(historical, self._filtered())

    def test_conflicting_historical_unit_sources_are_hidden(self):
        historical = self._job(params={})
        for source_type, unit_code in (("sctp", "101"), ("pwp", "102")):
            MsrEtlSyncUnit.objects.create(
                job_uuid=historical.id,
                source_type=source_type,
                kind=MsrEtlSyncUnit.Kind.INDIVIDUAL,
                unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
                unit_code=unit_code,
            )

        self.assertNotIn(historical, self._filtered())

    def test_location_import_jobs_keep_existing_visibility(self):
        location = self._job(
            job_type="ubr_locations_import",
            params={},
        )

        self.assertIn(location, self._filtered())

    def test_location_import_sync_logs_keep_existing_visibility(self):
        location = self._job(
            job_type="ubr_locations_import",
            params={},
        )
        MsrEtlSyncUnit.objects.create(
            job_uuid=location.id,
            source_type="ubr",
            kind=MsrEtlSyncUnit.Kind.LOCATION,
            unit_type=MsrEtlSyncUnit.UnitType.DISTRICT,
            unit_code="101",
        )
        self.owner.has_perms = Mock(return_value=True)

        result = Query.resolve_msr_etl_sync_units(
            None,
            self._info(),
            job_uuid=str(location.id),
        )

        self.assertEqual(result.total_count, 1)

    def test_feature_disabled_preserves_existing_history(self):
        unresolved = self._job(params={})
        self.enabled.return_value = False

        self.assertIn(unresolved, self._filtered())
        self.source_access.assert_not_called()

    @patch("msr_etl.job_access._historical_unit_sources")
    def test_all_plan_access_returns_core_queryset_without_source_scan(
        self,
        historical_sources,
    ):
        unresolved = self._job(params={})
        other_job = self._job(params={}, user=self.other)
        self.all_plan_access.return_value = True

        visible = self._filtered()

        self.assertIn(unresolved, visible)
        self.assertNotIn(other_job, visible)
        self.source_access.assert_not_called()
        historical_sources.assert_not_called()

    @patch("msr_etl.job_access._historical_unit_sources")
    def test_superuser_keeps_core_queryset_without_source_scan(
        self,
        historical_sources,
    ):
        job = self._job(params={}, user=self.superuser)
        self.all_plan_access.return_value = True

        visible = self._filtered(self.superuser)

        self.assertIn(job, visible)
        self.source_access.assert_not_called()
        historical_sources.assert_not_called()

    def test_core_job_ownership_still_applies_to_direct_lookup(self):
        job = self._job(params={"source_type": "sctp"}, user=self.other)

        with self.assertRaises(PermissionDenied):
            require_visible_job(self._info(self.owner), job.id)


class OptionalSocialProtectionJobAccessTest(SimpleTestCase):
    @patch("msr_etl.job_access.apps.is_installed", return_value=False)
    def test_all_plan_helper_is_optional(self, _installed):
        self.assertFalse(has_all_benefit_plans_access(Mock()))
