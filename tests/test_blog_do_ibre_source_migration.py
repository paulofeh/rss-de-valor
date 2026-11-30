from __future__ import annotations

import json
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

import pytz

from scripts.migrate_blog_do_ibre_source import (
    BlogDoIbreSourceMigrationError,
    EXPECTED_SOURCE,
    PROFILE_NAME,
    approved_seed_objects,
)
from scripts.private_feed_common import CANONICAL_FEED_BASE_URL, ConfigurationError
from scripts.source_migrations import (
    approved_seed_objects as dispatch_seed_objects,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
BLOG_URL = "https://blogdoibre.fgv.br/"
ARTICLE_URL = (
    "https://blogdoibre.fgv.br/posts/"
    "evolucao-da-divida-liquida-do-setor-publico-deficit-primario-ou-taxa-de-juros"
)


def article(**overrides: object) -> dict[str, object]:
    sp_tz = pytz.timezone("America/Sao_Paulo")
    candidate: dict[str, object] = {
        "title": (
            "Evolução da dívida líquida do setor público: "
            "déficit primário ou taxa de juros?"
        ),
        "link": ARTICLE_URL,
        "description": f"<p>{'conteúdo integral ' * 60}</p>",
        "author": "Fernando de Holanda Barbosa Filho",
        "pubdate": sp_tz.localize(datetime(2026, 11, 27, 12, 0)),
        "_enrichment_failed": False,
    }
    candidate.update(overrides)
    return candidate


class BlogDoIbreSourceMigrationTest(unittest.TestCase):
    def test_rejects_unknown_profile(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "unsupported"):
            approved_seed_objects(repo_root=REPO_ROOT, profile="unknown")

    @patch("scripts.migrate_blog_do_ibre_source.BlogDoIbreScraper")
    @patch("scripts.migrate_blog_do_ibre_source.load_source_inventory")
    def test_rejects_changed_source_before_collection(
        self, load_inventory: MagicMock, scraper_class: MagicMock
    ) -> None:
        load_inventory.return_value.source_by_feed_file = {
            EXPECTED_SOURCE["feed_file"]: {
                **EXPECTED_SOURCE,
                "url": "https://blogdoibre.fgv.br/outro/",
            }
        }
        with self.assertRaisesRegex(
            ConfigurationError, "source migration diverged"
        ):
            approved_seed_objects(repo_root=REPO_ROOT, profile=PROFILE_NAME)
        scraper_class.assert_not_called()

    @patch("scripts.migrate_blog_do_ibre_source.BlogDoIbreScraper")
    def test_rejects_invalid_seed_content(
        self, scraper_class: MagicMock
    ) -> None:
        cases = [
            ([], "invalid article count"),
            ([article()] * 6, "invalid article count"),
            ([article(), article()], "duplicate articles"),
            ([article(author="Autor não encontrado")], "unexpected author"),
            ([article(author=" ")], "unexpected author"),
            ([article(description="Resumo curto")], "incomplete content"),
            ([article(title=" ")], "empty title"),
            ([article(pubdate=datetime(2026, 11, 27))], "naive publication date"),
            ([article(link=ARTICLE_URL + "?tracking=yes")], "off-scope URL"),
            (
                [
                    article(
                        link=ARTICLE_URL.replace(
                            "https://", "https://user:secret@"
                        )
                    )
                ],
                "off-scope URL",
            ),
        ]
        for articles, error in cases:
            with self.subTest(error=error, articles=len(articles)):
                scraper_class.return_value.get_articles.return_value = articles
                with self.assertRaisesRegex(
                    BlogDoIbreSourceMigrationError, error
                ):
                    approved_seed_objects(
                        repo_root=REPO_ROOT, profile=PROFILE_NAME
                    )

    def test_direct_script_import_resolves_repository_packages(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                (
                    "import source_migrations; "
                    "print(source_migrations.BLOG_DO_IBRE_PROFILE)"
                ),
            ],
            cwd=REPO_ROOT / "scripts",
            check=False,
            capture_output=True,
            text=True,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), PROFILE_NAME)

    @patch("scripts.migrate_blog_do_ibre_source.BlogDoIbreScraper")
    def test_dispatch_builds_only_the_validated_feed_and_history(
        self,
        scraper_class: MagicMock,
    ) -> None:
        scraper_class.return_value.get_articles.return_value = [article()]

        object_data = dispatch_seed_objects(
            repo_root=REPO_ROOT,
            profile=PROFILE_NAME,
        )

        self.assertEqual(
            set(object_data),
            {
                "feeds/blog_do_ibre_feed.xml",
                "history/blog_do_ibre_history.json",
            },
        )
        self.assertTrue(
            all(isinstance(data, bytes) for data in object_data.values())
        )
        scraper_class.assert_called_once_with(BLOG_URL)
        scraper_class.return_value.get_articles.assert_called_once_with(
            limit=5
        )

        root = ET.fromstring(object_data["feeds/blog_do_ibre_feed.xml"])
        channel = root.find("channel")
        self.assertIsNotNone(channel)
        assert channel is not None
        item = channel.find("item")
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.findtext("link"), ARTICLE_URL)
        self.assertEqual(
            channel.find("{http://www.w3.org/2005/Atom}link").get("href"),
            f"{CANONICAL_FEED_BASE_URL}/feeds/blog_do_ibre_feed.xml",
        )
        self.assertEqual(
            json.loads(object_data["history/blog_do_ibre_history.json"]),
            {"last_article_link": ARTICLE_URL},
        )

    @patch("scripts.migrate_blog_do_ibre_source.BlogDoIbreScraper")
    def test_rejects_off_scope_articles(
        self,
        scraper_class: MagicMock,
    ) -> None:
        scraper_class.return_value.get_articles.return_value = [
            article(link="https://blogdoibre.fgv.br/categorias/cenarios")
        ]

        with self.assertRaisesRegex(
            BlogDoIbreSourceMigrationError,
            "off-scope URL",
        ):
            approved_seed_objects(
                repo_root=REPO_ROOT,
                profile=PROFILE_NAME,
            )

    @patch("scripts.migrate_blog_do_ibre_source.BlogDoIbreScraper")
    def test_rejects_failed_enrichment(
        self,
        scraper_class: MagicMock,
    ) -> None:
        scraper_class.return_value.get_articles.return_value = [
            article(_enrichment_failed=True)
        ]

        with self.assertRaisesRegex(
            BlogDoIbreSourceMigrationError,
            "failed enrichment",
        ):
            approved_seed_objects(
                repo_root=REPO_ROOT,
                profile=PROFILE_NAME,
            )


if __name__ == "__main__":
    unittest.main()
