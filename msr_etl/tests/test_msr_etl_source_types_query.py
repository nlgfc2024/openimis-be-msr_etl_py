from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from msr_etl.apps import MsrEtlConfig
from msr_etl.schema import Query


class ResolveMsrEtlSourceTypesTestCase(SimpleTestCase):

    def setUp(self):
        self.info = MagicMock()
        self.info.context.user.has_perms.return_value = True
        source_access = patch(
            "msr_etl.schema.filter_accessible_individual_source_types",
            side_effect=lambda _user, source_types: list(source_types),
        )
        source_access.start()
        self.addCleanup(source_access.stop)
        self._original_sources = MsrEtlConfig.sources
        MsrEtlConfig.sources = {"acme": {"connector": "msr_api", "base_url": "https://example.org"}}

    def tearDown(self):
        MsrEtlConfig.sources = self._original_sources

    def test_denies_unauthorized_user(self):
        self.info.context.user.has_perms.return_value = False
        with self.assertRaises(PermissionError):
            Query.resolve_msr_etl_source_types(None, self.info)

    def test_includes_ubr_and_configured_sources(self):
        result = Query.resolve_msr_etl_source_types(None, self.info)
        individual_values = [option.value for option in result.individual_source_types]
        location_values = [option.value for option in result.location_source_types]
        self.assertIn("ubr", individual_values)
        self.assertIn("acme", individual_values)
        self.assertIn("ubr", location_values)
        self.assertIn("acme", location_values)

    def test_uses_configured_display_name_as_label(self):
        MsrEtlConfig.sources = {
            "acme": {"connector": "msr_api", "base_url": "https://example.org", "display_name": "ACME Corp"},
        }
        result = Query.resolve_msr_etl_source_types(None, self.info)
        by_value = {option.value: option.label for option in result.individual_source_types}
        self.assertEqual(by_value["acme"], "ACME Corp")

    def test_falls_back_to_no_label_when_display_name_unset(self):
        result = Query.resolve_msr_etl_source_types(None, self.info)
        by_value = {option.value: option.label for option in result.individual_source_types}
        self.assertIsNone(by_value["acme"])

    def test_includes_configured_filter_schema_scoped_by_kind(self):
        individual_schema = [{"name": "district", "label": "District", "type": "location", "required": True}]
        location_schema = [{"name": "district", "label": "District", "type": "location", "required": False}]
        MsrEtlConfig.sources = {
            "acme": {
                "connector": "msr_api",
                "base_url": "https://example.org",
                "filter_schema": {"individual": individual_schema, "location": location_schema},
            },
        }
        result = Query.resolve_msr_etl_source_types(None, self.info)
        by_individual_value = {option.value: option.filter_schema for option in result.individual_source_types}
        by_location_value = {option.value: option.filter_schema for option in result.location_source_types}
        self.assertEqual(by_individual_value["acme"], individual_schema)
        self.assertEqual(by_location_value["acme"], location_schema)

    def test_falls_back_to_empty_filter_schema_when_unset(self):
        result = Query.resolve_msr_etl_source_types(None, self.info)
        by_value = {option.value: option.filter_schema for option in result.individual_source_types}
        self.assertEqual(by_value["acme"], [])


class ResolveMsrEtlFilterOptionsTestCase(SimpleTestCase):

    def setUp(self):
        self.info = MagicMock()
        self.info.context.user.has_perms.return_value = True
        access = patch("msr_etl.schema.require_individual_source_access")
        self.access = access.start()
        self.addCleanup(access.stop)
        self._original_sources = MsrEtlConfig.sources
        self.addCleanup(setattr, MsrEtlConfig, "sources", self._original_sources)
        MsrEtlConfig.sources = {"pwp": {
            "connector": "openimis_gql",
            "kind": "individual",
            "filter_schema": {"individual": [
                {"name": "location", "type": "location"},
                {"name": "benefit_plan", "type": "source_select", "options_from": "benefit_plans"},
            ]},
        }}

    def _resolve(self, field="benefit_plan"):
        return Query.resolve_msr_etl_filter_options(None, self.info, source_type="pwp", field=field)

    @patch("msr_etl.sources.OpenimisHouseholdSource.filter_options", return_value=[{"value": "p1", "label": "PH1"}])
    def test_lists_the_connector_options(self, filter_options):
        result = self._resolve()

        self.assertEqual([(o.value, o.label) for o in result], [("p1", "PH1")])
        self.access.assert_called_once_with(self.info.context.user, "pwp")
        filter_options.assert_called_once_with(
            "pwp", {"name": "benefit_plan", "type": "source_select", "options_from": "benefit_plans"},
        )

    def test_denies_unauthorized_user(self):
        self.info.context.user.has_perms.return_value = False
        with self.assertRaises(PermissionError):
            self._resolve()

    def test_rejects_a_field_that_is_not_a_source_select(self):
        with self.assertRaisesRegex(ValueError, "no source_select filter 'location'"):
            self._resolve("location")
