"""Generate self-hosted GitHub profile statistics and language SVGs."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from html import escape
import json
import os
from pathlib import Path
import sys
from typing import Callable
import urllib.error
import urllib.request

DEFAULT_EXCLUDED_REPOS: frozenset[str] = frozenset(
    {
        "donglua.github.io",
        "comp426",
        "Redventures-Movie-Quotes",
    }
)
DEFAULT_EXCLUDED_LANGS: frozenset[str] = frozenset({"HTML"})

GRAPHQL_URL = "https://api.github.com/graphql"

GRAPHQL_QUERY = """
query($login: String!, $after: String) {
  user(login: $login) {
    name
    login
    followers {
      totalCount
    }
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      totalPullRequestContributions
      totalIssueContributions
    }
    repositories(
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
      first: 100
      after: $after
      orderBy: { field: STARGAZERS, direction: DESC }
    ) {
      totalCount
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        name
        stargazerCount
        forkCount
        languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""

CARD_STYLE = """
    :root {
      --bg: #ffffff;
      --border: #d0d7de;
      --title: #0969da;
      --text: #1f2328;
      --muted: #656d76;
      --pill-bg: #f6f8fa;
      --track: #eaeef2;
      --accent: #0969da;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0d1117;
        --border: #30363d;
        --title: #58a6ff;
        --text: #e6edf3;
        --muted: #8b949e;
        --pill-bg: #161b22;
        --track: #21262d;
        --accent: #58a6ff;
      }
    }
    .card { fill: var(--bg); stroke: var(--border); stroke-width: 1; }
    .tile { fill: var(--pill-bg); }
    .title {
      font: 600 15px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: var(--title);
    }
    .subtitle {
      font: 500 11px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: var(--muted);
    }
    .label {
      font: 500 11.5px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: var(--muted);
    }
    .value {
      font: 700 15px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      fill: var(--text);
    }
    .lang-name {
      font: 600 12px -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      fill: var(--text);
    }
    .lang-pct {
      font: 500 11.5px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      fill: var(--muted);
    }
"""


@dataclass(frozen=True)
class ProfileStats:
    """Aggregated GitHub account metrics for SVG rendering."""

    name: str
    login: str
    total_stars: int
    total_forks: int
    total_commits: int
    total_prs: int
    total_issues: int
    public_repos: int
    followers: int


@dataclass(frozen=True)
class LanguageStat:
    """Aggregated language usage metrics for SVG rendering."""

    name: str
    color: str
    size: int
    percentage: float


GraphQLClient = Callable[[str, str, dict], dict]


def post_graphql(token: str, query: str, variables: dict) -> dict:
    """Execute a GitHub GraphQL API request and return the decoded JSON payload."""
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "donglua-profile-stats",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub GraphQL network error: {exc.reason}") from exc

    if payload.get("errors"):
        raise RuntimeError(f"GitHub GraphQL errors: {payload['errors']}")
    return payload


def fetch_github_data(
    username: str,
    token: str,
    graphql_client: GraphQLClient = post_graphql,
) -> tuple[dict, list[dict]]:
    """Fetch user profile metrics and all non-fork owned repositories with pagination."""
    cursor: str | None = None
    user_data: dict | None = None
    repo_nodes: list[dict] = []

    while True:
        response = graphql_client(
            token,
            GRAPHQL_QUERY,
            {"login": username, "after": cursor},
        )
        user = (response.get("data") or {}).get("user")
        if not user:
            raise RuntimeError(f"GitHub user '{username}' not found in GraphQL response.")

        if user_data is None:
            user_data = user

        repos = user.get("repositories") or {}
        repo_nodes.extend(repos.get("nodes") or [])

        page_info = repos.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break

    assert user_data is not None
    return user_data, repo_nodes


def build_stats(
    user_payload: dict,
    repo_nodes: list[dict],
    excluded_repos: set[str] | frozenset[str] = DEFAULT_EXCLUDED_REPOS,
    excluded_langs: set[str] | frozenset[str] = DEFAULT_EXCLUDED_LANGS,
    langs_count: int = 6,
) -> tuple[ProfileStats, list[LanguageStat]]:
    """Aggregate GitHub profile metrics and top-N language breakdown."""
    contributions = user_payload.get("contributionsCollection") or {}
    total_stars = sum(int(node.get("stargazerCount") or 0) for node in repo_nodes)
    total_forks = sum(int(node.get("forkCount") or 0) for node in repo_nodes)
    total_commits = int(contributions.get("totalCommitContributions") or 0) + int(
        contributions.get("restrictedContributionsCount") or 0
    )

    stats = ProfileStats(
        name=str(user_payload.get("name") or user_payload.get("login") or ""),
        login=str(user_payload.get("login") or ""),
        total_stars=total_stars,
        total_forks=total_forks,
        total_commits=total_commits,
        total_prs=int(contributions.get("totalPullRequestContributions") or 0),
        total_issues=int(contributions.get("totalIssueContributions") or 0),
        public_repos=int((user_payload.get("repositories") or {}).get("totalCount") or 0),
        followers=int((user_payload.get("followers") or {}).get("totalCount") or 0),
    )

    excluded_lower = {name.lower() for name in excluded_repos}
    excluded_langs_lower = {name.lower() for name in excluded_langs}
    lang_sizes: dict[str, int] = defaultdict(int)
    lang_colors: dict[str, str] = {}

    for node in repo_nodes:
        repo_name = str(node.get("name") or "")
        if repo_name.lower() in excluded_lower:
            continue
        edges = (node.get("languages") or {}).get("edges") or []
        for edge in edges:
            size = int(edge.get("size") or 0)
            lang_node = edge.get("node") or {}
            lang_name = str(lang_node.get("name") or "")
            if not lang_name or size <= 0 or lang_name.lower() in excluded_langs_lower:
                continue
            lang_sizes[lang_name] += size
            if lang_name not in lang_colors:
                lang_colors[lang_name] = str(lang_node.get("color") or "#8b949e")

    sorted_langs = sorted(lang_sizes.items(), key=lambda item: item[1], reverse=True)
    top_langs = sorted_langs[: max(0, langs_count)]
    top_total = sum(size for _, size in top_langs)

    languages = [
        LanguageStat(
            name=lang_name,
            color=lang_colors[lang_name],
            size=size,
            percentage=(size / top_total * 100.0) if top_total > 0 else 0.0,
        )
        for lang_name, size in top_langs
    ]
    return stats, languages


def _wrap_svg(width: int, height: int, aria_label: str, body: str) -> str:
    """Wrap SVG body markup in a themed, adaptive card container."""
    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'fill="none" xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="{escape(aria_label, quote=True)}">\n'
        f"  <style>{CARD_STYLE}  </style>\n"
        f'  <rect class="card" x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" />\n'
        f"{body}"
        f"</svg>\n"
    )


def render_stats_svg(stats: ProfileStats) -> str:
    """Render profile overview metrics into an adaptive light/dark SVG card."""
    display_name = stats.name or stats.login
    title_text = escape(f"{display_name}'s GitHub Stats")
    login_text = escape(f"@{stats.login}")

    metrics = [
        ("Total Stars", f"{stats.total_stars:,}", "#f59e0b"),
        ("Commits (1Y)", f"{stats.total_commits:,}", "#22c55e"),
        ("Pull Requests", f"{stats.total_prs:,}", "#8b5cf6"),
        ("Public Repos", f"{stats.public_repos:,}", "#06b6d4"),
        ("Followers", f"{stats.followers:,}", "#ec4899"),
        ("Issues", f"{stats.total_issues:,}", "#3b82f6"),
    ]

    tiles: list[str] = []
    col_width = 180
    row_height = 40
    start_x = 24
    start_y = 54

    for idx, (label, value, dot_color) in enumerate(metrics):
        col = idx % 2
        row = idx // 2
        x = start_x + col * (col_width + 12)
        y = start_y + row * (row_height + 6)
        tiles.append(
            f'  <rect class="tile" x="{x}" y="{y}" width="{col_width}" height="{row_height}" rx="7" />\n'
            f'  <circle cx="{x + 14}" cy="{y + 14}" r="3.5" fill="{escape(dot_color, quote=True)}" />\n'
            f'  <text class="label" x="{x + 24}" y="{y + 18}">{escape(label)}</text>\n'
            f'  <text class="value" x="{x + 14}" y="{y + 34}">{escape(value)}</text>\n'
        )

    body = (
        f'  <text class="title" x="24" y="32">{title_text}</text>\n'
        f'  <text class="subtitle" x="396" y="32" text-anchor="end">{login_text}</text>\n'
        + "".join(tiles)
    )
    return _wrap_svg(420, 196, f"{display_name} GitHub Stats", body)


def render_langs_svg(langs: list[LanguageStat], login: str) -> str:
    """Render top languages stacked bar and legend into an adaptive SVG card."""
    title_text = "Top Languages"
    subtitle_text = escape(f"@{login} · non-fork repos")

    if not langs:
        body = (
            f'  <text class="title" x="24" y="32">{title_text}</text>\n'
            f'  <text class="subtitle" x="396" y="32" text-anchor="end">{subtitle_text}</text>\n'
            f'  <text class="label" x="24" y="104">No language data available.</text>\n'
        )
        return _wrap_svg(420, 196, f"{login} Top Languages", body)

    bar_x = 24
    bar_y = 52
    bar_width = 372
    bar_height = 10

    segments: list[str] = []
    offset_x = float(bar_x)
    for idx, lang in enumerate(langs):
        if idx == len(langs) - 1:
            seg_width = max(0.0, (bar_x + bar_width) - offset_x)
        else:
            seg_width = bar_width * (lang.percentage / 100.0)
        segments.append(
            f'    <rect x="{offset_x:.2f}" y="{bar_y}" width="{seg_width:.2f}" '
            f'height="{bar_height}" fill="{escape(lang.color, quote=True)}" />\n'
        )
        offset_x += seg_width

    legend_items: list[str] = []
    start_y = 88
    row_step = 32
    col_step = 192
    for idx, lang in enumerate(langs):
        col = idx % 2
        row = idx // 2
        x = bar_x + col * col_step
        y = start_y + row * row_step
        legend_items.append(
            f'  <circle cx="{x + 5}" cy="{y - 4}" r="5" fill="{escape(lang.color, quote=True)}" />\n'
            f'  <text class="lang-name" x="{x + 17}" y="{y}">{escape(lang.name)}</text>\n'
            f'  <text class="lang-pct" x="{x + 174}" y="{y}" text-anchor="end">{lang.percentage:.1f}%</text>\n'
        )

    body = (
        f'  <defs>\n'
        f'    <clipPath id="lang-bar-clip">\n'
        f'      <rect x="{bar_x}" y="{bar_y}" width="{bar_width}" height="{bar_height}" rx="5" />\n'
        f'    </clipPath>\n'
        f'  </defs>\n'
        f'  <text class="title" x="24" y="32">{title_text}</text>\n'
        f'  <text class="subtitle" x="396" y="32" text-anchor="end">{subtitle_text}</text>\n'
        f'  <rect x="{bar_x}" y="{bar_y}" width="{bar_width}" height="{bar_height}" rx="5" fill="var(--track)" />\n'
        f'  <g clip-path="url(#lang-bar-clip)">\n'
        + "".join(segments)
        + "  </g>\n"
        + "".join(legend_items)
    )
    return _wrap_svg(420, 196, f"{login} Top Languages", body)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Generate GitHub profile SVG cards.")
    parser.add_argument("--username", default="donglua", help="GitHub username to query.")
    parser.add_argument("--output-dir", default="assets", help="Output directory for SVG files.")
    parser.add_argument(
        "--exclude-repos",
        default=",".join(sorted(DEFAULT_EXCLUDED_REPOS)),
        help="Comma-separated repository names to exclude from language calculation.",
    )
    parser.add_argument(
        "--exclude-langs",
        default=",".join(sorted(DEFAULT_EXCLUDED_LANGS)),
        help="Comma-separated language names to exclude from language calculation.",
    )
    parser.add_argument("--langs-count", type=int, default=6, help="Maximum languages to render.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = parse_args(argv)
    token = os.environ.get("PROFILE_STATS_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        print(
            "Error: set PROFILE_STATS_TOKEN or GITHUB_TOKEN to query the GitHub GraphQL API.",
            file=sys.stderr,
        )
        return 1

    excluded = {name.strip() for name in args.exclude_repos.split(",") if name.strip()}
    excluded_langs = {name.strip() for name in args.exclude_langs.split(",") if name.strip()}
    user_data, repo_nodes = fetch_github_data(args.username, token)
    stats, langs = build_stats(
        user_data,
        repo_nodes,
        excluded_repos=excluded,
        excluded_langs=excluded_langs,
        langs_count=args.langs_count,
    )

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stats.svg").write_text(render_stats_svg(stats), encoding="utf-8")
    (out_dir / "langs.svg").write_text(render_langs_svg(langs, stats.login), encoding="utf-8")
    print(f"Generated {out_dir / 'stats.svg'} and {out_dir / 'langs.svg'} for {stats.login}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
