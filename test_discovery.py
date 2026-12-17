import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from assess import scan, NoRedirect, main


@patch.dict(
    os.environ,
    {
        "GITLAB_TOKEN": "test-only",
        "AZURE_DEVOPS_PAT": "test-only",
        "BITBUCKET_TOKEN": "test-only",
        "BITBUCKET_EMAIL": "demo@example.org",
    },
    clear=True,
)
class Discovery(unittest.TestCase):
    @patch("assess.fetch")
    def test_gitlab(self, api):
        api.side_effect = [
            ([{"id": 1}], {"X-Next-Page": "2"}),
            (
                {
                    "id": 1,
                    "statistics": {
                        "repository_size": 1073741824,
                        "lfs_objects_size": 40,
                    },
                },
                {},
            ),
            ([{"id": 2}], {"X-Next-Page": ""}),
            ({"id": 2, "archived": True, "path": "private-name"}, {}),
        ]
        report = scan("gitlab", "example/sub", 5)
        self.assertIn("example%2Fsub", api.call_args_list[0].args[0])
        for key in [
            "LFS data reported",
            "Archived",
            "Repository size unconfirmed",
            "Repository at least 1 GiB",
        ]:
            self.assertIn(f"| {key} | 1 |", report)
        self.assertNotIn("private-name", report)

    @patch("assess.fetch")
    def test_azure(self, api):
        api.side_effect = [
            (
                {"value": [{"id": "a", "size": 20}]},
                {"x-ms-continuationtoken": "next page"},
            ),
            ({"value": [{"id": "b", "isDisabled": True}]}, {}),
        ]
        report = scan("azure-devops", "org/Test Project", 10)
        self.assertIn("org/Test%20Project/", api.call_args.args[0])
        self.assertIn("continuationToken=next+page", api.call_args.args[0])
        self.assertIn("| Disabled | 1 |", report)
        self.assertIn("| Repositories | 2 |", report)

    @patch("assess.fetch")
    def test_bitbucket(self, api):
        api.side_effect = [
            (
                {
                    "values": [{"uuid": "a", "size": 10, "has_wiki": True}],
                    "next": "https://api.bitbucket.org/2.0/repositories/team?page=2",
                },
                {},
            ),
            ({"values": [{"uuid": "b", "size": 20}]}, {}),
        ]
        self.assertIn("| Wiki enabled | 1 |", scan("bitbucket", "team", 2))
        self.assertTrue(api.call_args.args[1]["Authorization"].startswith("Basic "))

    @patch("assess.fetch")
    def test_foreign_page_and_redirect(self, api):
        api.return_value = ({"values": [], "next": "https://example.org/"}, {})
        with self.assertRaises(ValueError):
            scan("bitbucket", "team", 100)
        api.assert_called_once()
        self.assertIsNone(NoRedirect().redirect_request(None))

    @patch("assess.fetch")
    def test_partial(self, api):
        api.return_value = ({"value": [{"id": "a"}, {"id": "b"}]}, {})
        with self.assertRaisesRegex(SystemExit, "exceeds"):
            scan("azure-devops", "org", 1)
        api.return_value = ({"value": []}, {})
        with self.assertRaisesRegex(SystemExit, "No visible"):
            scan("azure-devops", "org", 1)

    @patch("assess.fetch")
    def test_failure_redacts(self, api):
        api.side_effect = HTTPError("private-url", 403, "private-name", {}, None)
        with (
            patch("sys.argv", ["assess", "gitlab", "example"]),
            self.assertRaises(SystemExit) as ex,
        ):
            main()
        self.assertIn("403", str(ex.exception))
        self.assertNotIn("private", str(ex.exception))

    @patch("assess.fetch")
    def test_invalid_inputs(self, api):
        with self.assertRaises(ValueError):
            scan("gitlab", "../fake", 10)
        del os.environ["BITBUCKET_TOKEN"]
        with self.assertRaises(SystemExit):
            scan("bitbucket", "team", 1)
        api.assert_not_called()
