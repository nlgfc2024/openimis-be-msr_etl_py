from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase, TestCase, override_settings

from core.test_helpers import create_test_technical_user
from msr_etl.source_access import (
    benefit_plan_access_control_enabled,
    can_access_individual_source,
    filter_accessible_individual_source_types,
    get_source_benefit_plan_ids,
    require_individual_source_access,
)
from social_protection.apps import SocialProtectionConfig
from social_protection.models import BenefitPlan, UserBenefitPlanAccess


class OptionalSocialProtectionSourceAccessTest(SimpleTestCase):
    @patch("msr_etl.source_access.apps.is_installed", return_value=False)
    def test_missing_social_protection_preserves_legacy_access(
        self,
        _installed,
    ):
        user = Mock()

        self.assertFalse(benefit_plan_access_control_enabled())
        self.assertEqual(get_source_benefit_plan_ids("legacy"), [])
        self.assertEqual(
            require_individual_source_access(user, "legacy"),
            "legacy",
        )
        self.assertTrue(can_access_individual_source(user, "legacy"))
        self.assertEqual(
            filter_accessible_individual_source_types(
                user,
                ["legacy", "other"],
            ),
            ["legacy", "other"],
        )

    def test_feature_state_delegates_to_shared_authorization_service(self):
        with patch(
            "social_protection.benefit_plan_access."
            "benefit_plan_access_control_enabled",
            return_value=True,
        ) as shared_enabled:
            self.assertTrue(benefit_plan_access_control_enabled())
        shared_enabled.assert_called_once_with()


class SourceAccessPolicyTest(SimpleTestCase):
    def test_disabled_feature_does_not_resolve_source_mapping(self):
        enabled = Mock(return_value=False)
        require_plan = Mock()
        with patch(
            "msr_etl.source_access._shared_access_helpers",
            return_value=(enabled, require_plan),
        ), patch(
            "msr_etl.source_access.get_source_benefit_plan_ids",
        ) as plan_ids:
            result = require_individual_source_access(Mock(), "legacy")

        self.assertEqual(result, "legacy")
        plan_ids.assert_not_called()
        require_plan.assert_not_called()

    def test_shared_source_requires_every_mapped_plan(self):
        user = Mock()
        require_plan = Mock()
        with patch(
            "msr_etl.source_access._shared_access_helpers",
            return_value=(lambda: True, require_plan),
        ), patch(
            "msr_etl.source_access.get_source_benefit_plan_ids",
            return_value=["plan-a", "plan-b"],
        ):
            require_individual_source_access(user, "shared")

        self.assertEqual(
            require_plan.call_args_list,
            [
                call(user, "plan-a"),
                call(user, "plan-b"),
            ],
        )

    def test_unmapped_source_is_rejected_before_assignment_bypasses(self):
        require_plan = Mock()
        source_type = "source-without-plan"
        with patch(
            "msr_etl.source_access._shared_access_helpers",
            return_value=(lambda: True, require_plan),
        ), patch(
            "msr_etl.source_access.get_source_benefit_plan_ids",
            return_value=[],
        ):
            with self.assertRaisesMessage(PermissionDenied, source_type):
                require_individual_source_access(Mock(), source_type)

        require_plan.assert_not_called()


@override_settings(ROW_SECURITY=False)
class BenefitPlanSourceAccessTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.audit_user = create_test_technical_user(
            username="etl-source-access-audit"
        )
        cls.upg_user = create_test_technical_user(
            username="etl-source-access-upg"
        )
        cls.rmep_user = create_test_technical_user(
            username="etl-source-access-rmep"
        )
        cls.both_user = create_test_technical_user(
            username="etl-source-access-both"
        )
        cls.none_user = create_test_technical_user(
            username="etl-source-access-none"
        )
        cls.superuser = create_test_technical_user(
            username="etl-source-access-superuser",
            super_user=True,
        )

        cls.upg = cls._plan("ETLUPG001", "UPG", "sctp")
        cls.rmep = cls._plan("ETLRMEP01", "RMEP", "pwp")
        cls.shared_a = cls._plan("ETLSHRA01", "Shared A", "shared")
        cls.shared_b = cls._plan("ETLSHRB01", "Shared B", "shared")
        cls.deleted = cls._plan(
            "ETLDEL001",
            "Deleted",
            "deleted-only",
            is_deleted=True,
        )

        cls._assign(cls.upg_user, cls.upg)
        cls._assign(cls.rmep_user, cls.rmep)
        cls._assign(cls.both_user, cls.upg)
        cls._assign(cls.both_user, cls.rmep)
        cls._assign(cls.upg_user, cls.shared_a)
        cls._assign(cls.both_user, cls.shared_a)
        cls._assign(cls.both_user, cls.shared_b)

    @classmethod
    def _plan(cls, code, name, source_type, **kwargs):
        plan = BenefitPlan(
            code=code,
            name=name,
            json_ext={"data_source": source_type},
            **kwargs,
        )
        plan.save(user=cls.audit_user)
        return plan

    @classmethod
    def _assign(cls, user, plan):
        assignment = UserBenefitPlanAccess(user=user, benefit_plan=plan)
        assignment.save(user=cls.audit_user)

    def setUp(self):
        self.original_enabled = (
            SocialProtectionConfig.enable_benefit_plan_access_control
        )
        self.original_all_perms = (
            SocialProtectionConfig.gql_benefit_plan_all_access_perms
        )
        SocialProtectionConfig.enable_benefit_plan_access_control = True
        SocialProtectionConfig.gql_benefit_plan_all_access_perms = ["160006"]

    def tearDown(self):
        SocialProtectionConfig.enable_benefit_plan_access_control = (
            self.original_enabled
        )
        SocialProtectionConfig.gql_benefit_plan_all_access_perms = (
            self.original_all_perms
        )

    def test_upg_and_rmep_assignments_are_isolated_by_source(self):
        self.assertTrue(can_access_individual_source(self.upg_user, "sctp"))
        self.assertFalse(can_access_individual_source(self.upg_user, "pwp"))
        self.assertTrue(can_access_individual_source(self.rmep_user, "pwp"))
        self.assertFalse(can_access_individual_source(self.rmep_user, "sctp"))

    def test_user_assigned_to_both_can_access_both_sources(self):
        self.assertTrue(can_access_individual_source(self.both_user, "sctp"))
        self.assertTrue(can_access_individual_source(self.both_user, "pwp"))

    def test_user_without_assignments_cannot_access_individual_sources(self):
        self.assertFalse(can_access_individual_source(self.none_user, "sctp"))
        self.assertFalse(can_access_individual_source(self.none_user, "pwp"))

    def test_superuser_and_all_plan_user_retain_mapped_source_access(self):
        all_plan_user = SimpleNamespace(
            is_superuser=False,
            is_anonymous=False,
            has_perms=Mock(return_value=True),
        )

        self.assertTrue(can_access_individual_source(self.superuser, "sctp"))
        self.assertTrue(can_access_individual_source(self.superuser, "pwp"))
        self.assertTrue(can_access_individual_source(all_plan_user, "sctp"))
        self.assertTrue(can_access_individual_source(all_plan_user, "pwp"))

    def test_shared_source_requires_access_to_every_active_plan(self):
        self.assertFalse(can_access_individual_source(self.upg_user, "shared"))
        self.assertTrue(can_access_individual_source(self.both_user, "shared"))

    def test_unmapped_and_deleted_only_sources_are_rejected(self):
        with self.assertRaisesMessage(PermissionDenied, "unmapped"):
            require_individual_source_access(self.superuser, "unmapped")
        with self.assertRaisesMessage(PermissionDenied, "deleted-only"):
            require_individual_source_access(self.superuser, "deleted-only")

    def test_mapping_resolves_active_plans_from_json_ext(self):
        self.assertEqual(get_source_benefit_plan_ids("sctp"), [self.upg.id])
        self.assertEqual(
            set(get_source_benefit_plan_ids("shared")),
            {self.shared_a.id, self.shared_b.id},
        )

    def test_filter_returns_only_fully_authorized_sources(self):
        source_types = ["sctp", "pwp", "shared", "unmapped"]

        self.assertEqual(
            filter_accessible_individual_source_types(
                self.upg_user,
                source_types,
            ),
            ["sctp"],
        )
        self.assertEqual(
            filter_accessible_individual_source_types(
                self.both_user,
                source_types,
            ),
            ["sctp", "pwp", "shared"],
        )

    def test_disabled_feature_preserves_legacy_unmapped_access(self):
        SocialProtectionConfig.enable_benefit_plan_access_control = False

        self.assertEqual(
            require_individual_source_access(self.none_user, "unmapped"),
            "unmapped",
        )
        self.assertEqual(
            filter_accessible_individual_source_types(
                self.none_user,
                ["sctp", "pwp", "unmapped"],
            ),
            ["sctp", "pwp", "unmapped"],
        )
