import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / ".github" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import generate_stats  # noqa: E402


def _make_repo(name: str, stars: int, forks: int, langs: list[tuple[str, str, int]]) -> dict:
    return {
        "name": name,
        "stargazerCount": stars,
        "forkCount": forks,
        "languages": {
            "edges": [
                {"size": size, "node": {"name": lang_name, "color": color}}
                for lang_name, color, size in langs
            ]
        },
    }


def _make_user(
    name: str = "Donglua <dev>",
    login: str = "donglua",
    commits: int = 900,
    restricted: int = 100,
    prs: int = 39,
    issues: int = 5,
    followers: int = 246,
    total_repos: int = 42,
) -> dict:
    return {
        "name": name,
        "login": login,
        "followers": {"totalCount": followers},
        "contributionsCollection": {
            "totalCommitContributions": commits,
            "restrictedContributionsCount": restricted,
            "totalPullRequestContributions": prs,
            "totalIssueContributions": issues,
        },
        "repositories": {"totalCount": total_repos},
    }


class TestGenerateStats(unittest.TestCase):
    def test_build_stats_aggregates_metrics_and_excludes_repos_from_languages(self) -> None:
        user = _make_user()
        repos = [
            _make_repo("AndroidScreenAdapt", 10, 2, [("Kotlin", "#A97BFF", 700)]),
            _make_repo("JZOfficeKit", 5, 1, [("Rust", "#dea584", 300)]),
            _make_repo("donglua.github.io", 0, 0, [("HTML", "#e34c26", 50000)]),
        ]

        stats, langs = generate_stats.build_stats(
            user,
            repos,
            excluded_repos={"donglua.github.io"},
            langs_count=6,
        )

        self.assertEqual(stats.total_stars, 15)
        self.assertEqual(stats.total_forks, 3)
        self.assertEqual(stats.total_commits, 1000)
        self.assertEqual(stats.total_prs, 39)
        self.assertEqual(stats.total_issues, 5)
        self.assertEqual(stats.followers, 246)
        self.assertEqual(stats.public_repos, 42)

        self.assertEqual([lang.name for lang in langs], ["Kotlin", "Rust"])
        self.assertAlmostEqual(langs[0].percentage, 70.0, places=1)
        self.assertAlmostEqual(langs[1].percentage, 30.0, places=1)

    def test_build_stats_limits_top_languages_and_normalizes_percentages(self) -> None:
        user = _make_user()
        repos = [
            _make_repo(
                "multi",
                1,
                0,
                [
                    ("Kotlin", "#A97BFF", 500),
                    ("Rust", "#dea584", 300),
                    ("Swift", "#F05138", 200),
                    ("Shell", "#89e051", 100),
                ],
            )
        ]

        _, langs = generate_stats.build_stats(user, repos, excluded_repos=set(), langs_count=2)

        self.assertEqual(len(langs), 2)
        self.assertEqual([lang.name for lang in langs], ["Kotlin", "Rust"])
        self.assertAlmostEqual(sum(lang.percentage for lang in langs), 100.0, places=1)

    def test_build_stats_excludes_specified_languages_and_query_uses_public_privacy(self) -> None:
        user = _make_user()
        repos = [
            _make_repo(
                "web",
                1,
                0,
                [
                    ("HTML", "#e34c26", 9000),
                    ("Kotlin", "#A97BFF", 700),
                    ("Rust", "#dea584", 300),
                ],
            )
        ]

        _, langs = generate_stats.build_stats(
            user,
            repos,
            excluded_repos=set(),
            excluded_langs={"HTML"},
        )

        self.assertEqual([lang.name for lang in langs], ["Kotlin", "Rust"])
        self.assertIn("privacy: PUBLIC", generate_stats.GRAPHQL_QUERY)

    def test_render_svgs_produce_valid_xml_with_escaped_text(self) -> None:
        user = _make_user(name="Dong & <Lua>")
        repos = [_make_repo("A", 1234, 12, [("C++ & Rust", "#dea584", 100)])]
        stats, langs = generate_stats.build_stats(user, repos, excluded_repos=set())

        stats_svg = generate_stats.render_stats_svg(stats)
        langs_svg = generate_stats.render_langs_svg(langs, stats.login)

        stats_root = ET.fromstring(stats_svg)
        langs_root = ET.fromstring(langs_svg)

        self.assertTrue(stats_root.tag.endswith("svg"))
        self.assertTrue(langs_root.tag.endswith("svg"))
        self.assertIn("1,234", stats_svg)
        self.assertIn("Dong &amp; &lt;Lua&gt;", stats_svg)
        self.assertIn("C++ &amp; Rust", langs_svg)
        self.assertIn("prefers-color-scheme: dark", stats_svg)
        self.assertIn("prefers-color-scheme: dark", langs_svg)

    def test_render_langs_svg_handles_empty_languages(self) -> None:
        langs_svg = generate_stats.render_langs_svg([], "donglua")
        langs_root = ET.fromstring(langs_svg)
        self.assertTrue(langs_root.tag.endswith("svg"))
        self.assertIn("No language data", langs_svg)

    def test_fetch_github_data_paginates_repositories(self) -> None:
        pages = [
            {
                "data": {
                    "user": {
                        **_make_user(total_repos=2),
                        "repositories": {
                            "totalCount": 2,
                            "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"},
                            "nodes": [_make_repo("Repo1", 2, 0, [("Kotlin", "#A97BFF", 100)])],
                        },
                    }
                }
            },
            {
                "data": {
                    "user": {
                        **_make_user(total_repos=2),
                        "repositories": {
                            "totalCount": 2,
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [_make_repo("Repo2", 3, 1, [("Rust", "#dea584", 200)])],
                        },
                    }
                }
            },
        ]
        seen_cursors: list[str | None] = []

        def fake_graphql(_token: str, _query: str, variables: dict) -> dict:
            cursor = variables.get("after")
            seen_cursors.append(cursor)
            return pages[0] if cursor is None else pages[1]

        user_data, repo_nodes = generate_stats.fetch_github_data(
            "donglua",
            "dummy-token",
            graphql_client=fake_graphql,
        )

        self.assertEqual(seen_cursors, [None, "cursor-1"])
        self.assertEqual(user_data["login"], "donglua")
        self.assertEqual([node["name"] for node in repo_nodes], ["Repo1", "Repo2"])


if __name__ == "__main__":
    unittest.main()
