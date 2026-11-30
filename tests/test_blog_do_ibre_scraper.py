from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytz

from main import CONTENT_PRESERVATION_LIMITS
from src.scrapers import BlogDoIbreScraper, get_scraper_class


REPO_ROOT = Path(__file__).resolve().parents[1]

LISTING_HTML = """<!DOCTYPE html>
<html lang="pt-br">
<body>
  <div class="view view-posts-home">
    <div class="view-content">
      <div class="views-row">
        <article class="node node--type-post node--view-mode-teaser">
          <h3 class="post-title-teaser views-field-title">
            <a href="/posts/primeiro-post?utm_source=test" rel="bookmark">
              Primeiro post de análise fiscal
            </a>
          </h3>
          <div class="views-field-nothing-1">
            <div class="autores-post">
              Por
              <div class="field field--name-field-post-autores">
                <div class="field__item"><a href="/autores/autora-um">Autora Um</a></div>
                <div class="field__item"><a href="/autores/autor-dois">Autor Dois</a></div>
              </div>
            </div>
            <div class="data-post">27 de Março de 2026</div>
          </div>
          <div class="post-teaser-body">
            <p>Resumo inicial do primeiro post.</p>
          </div>
        </article>
      </div>
      <div class="views-row">
        <article class="node node--type-post node--view-mode-teaser">
          <h3 class="post-title-teaser views-field-title">
            <a href="/posts/primeiro-post" rel="bookmark">
              Duplicado que deve ser ignorado
            </a>
          </h3>
          <div class="data-post">27 de Março de 2026</div>
        </article>
      </div>
      <div class="views-row">
        <article class="node node--type-post node--view-mode-teaser">
          <h3 class="post-title-teaser views-field-title">
            <a href="/posts/segundo-post" rel="bookmark">
              Segundo post sem corpo disponivel
            </a>
          </h3>
          <div class="autores-post">
            <div class="field field--name-field-post-autores">
              <div class="field__item"><a href="/autores/autor-tres">Autor Três</a></div>
            </div>
          </div>
          <div class="data-post">26 de Novembro de 2026</div>
          <div class="post-teaser-body">
            <p>Teaser preservado quando o corpo falha.</p>
          </div>
        </article>
      </div>
    </div>
  </div>
</body>
</html>
"""

POST_1_HTML = """<!DOCTYPE html>
<html lang="pt-br">
<body>
  <article class="node node--type-post node--view-mode-full node-post">
    <div class="post-title">Primeiro post de análise fiscal</div>
    <div class="field field--name-field-post-imagem">
      <div class="field__item">
        <img src="/sites/default/files/capa.jpg" alt="Capa fiscal" />
      </div>
    </div>
    <div class="post-data">27 mar 2026</div>
    <div class="field field--name-body">
      <div class="field__item">
        <p><strong>Resumo expandido</strong> com <a href="/categorias/cenarios">link interno</a>.</p>
        <p><img src="data:image/png;base64,AAAA" alt="inline" /></p>
        <p>Grafico hospedado: <img src="/sites/default/files/grafico.png" srcset="/sites/default/files/grafico.png 1x" alt="Grafico" /></p>
        <script>alert('x')</script>
      </div>
    </div>
  </article>
</body>
</html>
"""

POST_2_HTML = """<!DOCTYPE html>
<html lang="pt-br">
<body>
  <article class="node node--type-post node--view-mode-full node-post">
    <div class="field field--name-field-post-imagem">
      <div class="field__item">
        <img src="/sites/default/files/apenas-capa.jpg" alt="Sem corpo" />
      </div>
    </div>
  </article>
</body>
</html>
"""


def _mock_response(html: str) -> MagicMock:
    response = MagicMock()
    response.content = html.encode("utf-8")
    response.raise_for_status.return_value = None
    return response


class BlogDoIbreScraperTest(unittest.TestCase):
    def test_registry_config_and_preservation_limit(self) -> None:
        self.assertIs(
            get_scraper_class("BlogDoIbreScraper"),
            BlogDoIbreScraper,
        )
        self.assertEqual(
            CONTENT_PRESERVATION_LIMITS["BlogDoIbreScraper"],
            5,
        )
        sources = json.loads(
            (REPO_ROOT / "config" / "sources_config.json").read_text(
                encoding="utf-8"
            )
        )["sources"]
        matching = [
            source
            for source in sources
            if source["feed_file"] == "blog_do_ibre_feed.xml"
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(
            matching[0],
            {
                "name": "Blog do IBRE (FGV)",
                "url": "https://blogdoibre.fgv.br/",
                "feed_file": "blog_do_ibre_feed.xml",
                "history_file": "blog_do_ibre_history.json",
                "scraper": "BlogDoIbreScraper",
                "group": "outros",
            },
        )

    def test_parses_portuguese_dates_with_sao_paulo_timezone(self) -> None:
        scraper = BlogDoIbreScraper("https://blogdoibre.fgv.br/")
        sp_tz = pytz.timezone("America/Sao_Paulo")

        self.assertEqual(
            scraper._parse_date("27 de Março de 2026"),
            sp_tz.localize(datetime(2026, 3, 27, 12, 0)),
        )
        self.assertEqual(
            scraper._parse_date("27 nov 2026"),
            sp_tz.localize(datetime(2026, 11, 27, 12, 0)),
        )
        self.assertIsNone(scraper._parse_date("data invalida"))

    @patch("src.scrapers.requests_retry_session")
    def test_collects_deduplicates_cleans_and_marks_enrichment_failures(
        self,
        session_factory: MagicMock,
    ) -> None:
        session = session_factory.return_value
        session.get.side_effect = [
            _mock_response(LISTING_HTML),
            _mock_response(POST_1_HTML),
            _mock_response(POST_2_HTML),
        ]

        scraper = BlogDoIbreScraper("https://blogdoibre.fgv.br/")
        articles = scraper.get_articles(limit=5)

        self.assertEqual(len(articles), 2)

        first = articles[0]
        self.assertEqual(first["title"], "Primeiro post de análise fiscal")
        self.assertEqual(
            first["link"],
            "https://blogdoibre.fgv.br/posts/primeiro-post",
        )
        self.assertEqual(first["author"], "Autora Um, Autor Dois")
        self.assertFalse(first["_enrichment_failed"])
        self.assertIn(
            'https://blogdoibre.fgv.br/sites/default/files/capa.jpg',
            first["description"],
        )
        self.assertIn(
            'https://blogdoibre.fgv.br/categorias/cenarios',
            first["description"],
        )
        self.assertIn(
            'https://blogdoibre.fgv.br/sites/default/files/grafico.png',
            first["description"],
        )
        self.assertNotIn("data:image/png", first["description"])
        self.assertNotIn("<script>", first["description"])

        second = articles[1]
        self.assertEqual(
            second["link"],
            "https://blogdoibre.fgv.br/posts/segundo-post",
        )
        self.assertEqual(second["author"], "Autor Três")
        self.assertTrue(second["_enrichment_failed"])
        self.assertIn("Teaser preservado", second["description"])


if __name__ == "__main__":
    unittest.main()
