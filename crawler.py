from __future__ import annotations

import argparse
import re
import ssl
import sys
import time
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen


# класс для извлечения ссылок <a>
class LinkExtractor(HTMLParser):
    """
    простой HTML-парсер, который собирает все ссылки из тегов <a>.
    """

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []  # сюда складываются найденные href

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """
        вызывается при встрече открывающего тега.
        нас интересуют только <a href="...">.
        """
        if tag.lower() != "a":
            return

        for key, value in attrs:
            if key.lower() == "href" and value:
                self.links.append(value)
                break


# нормализация URL
def normalize_url(url: str) -> str:
    """
    приводит URL к канонической форме:
        - только http/https
        - нормализует регистр схемы и домена
        - корректно кодирует path и query
        - убирает fragment (#...)
    """
    parts = urlsplit(url.strip())

    # разрешаем только http/https
    if parts.scheme not in {"http", "https"}:
        return ""

    path = quote(parts.path or "/", safe="/%:@-._~!$&'()*+,;=")
    query = quote(parts.query, safe="=&%:@-._~!$'()*+,;/?")

    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))

# проверка, что страница русскоязычная
def is_russian_page(headers: dict[str, str], html: str) -> bool:
    """
    проверяет язык страницы:
        1. По HTTP-заголовку Content-Language
        2. По атрибуту <html lang="ru">
        3. По meta property="og:locale"
    """

    # 1. проверка заголовка
    content_language = headers.get("Content-Language", "").lower()
    if "ru" in content_language:
        return True

    # 2. проверка <html lang="...">
    html_tag_match = re.search(
        r"<html[^>]*\blang\s*=\s*['\"]?([^'\">\s]+)",
        html,
        flags=re.IGNORECASE,
    )
    if html_tag_match and html_tag_match.group(1).lower().startswith("ru"):
        return True

    # 3. проверка og:locale
    og_locale_match = re.search(
        r"<meta[^>]+property=['\"]og:locale['\"][^>]+content=['\"]([^'\"]+)",
        html,
        flags=re.IGNORECASE,
    )
    if og_locale_match and og_locale_match.group(1).lower().startswith("ru"):
        return True

    return False


# ограничение домена и типа страниц
def allowed_url(url: str, allowed_domains: set[str]) -> bool:
    """
    разрешаем только:
        - те же домены, что и в seeds
        - путь должен начинаться с /wiki/
        - исключаем служебные страницы (с двоеточием, например Category:)
    """
    parts = urlsplit(url)

    # проверка домена
    if parts.netloc not in allowed_domains:
        return False

    # только статьи /wiki/...
    if not parts.path.startswith("/wiki/"):
        return False

    article_name = parts.path.removeprefix("/wiki/")
    if not article_name:
        return False

    # исключаем служебные namespace
    if ":" in article_name:
        return False

    return True


# чтение seed URL из файла
def read_seed_urls(path: Path) -> list[str]:
    """
    читает файл seeds.txt:
        - игнорирует пустые строки и комментарии
        - нормализует URL
    """
    seeds: list[str] = []

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        normalized = normalize_url(stripped)
        if normalized:
            seeds.append(normalized)

    return seeds


# извлечение ссылок со страницы
def extract_links(base_url: str, html: str, allowed_domains: set[str]) -> Iterable[str]:
    """
    парсит HTML, извлекает ссылки и:
        - делает их абсолютными
        - нормализует
        - фильтрует по allowed_url
    """
    parser = LinkExtractor()
    parser.feed(html)

    for href in parser.links:
        absolute = normalize_url(urljoin(base_url, href))
        if absolute and allowed_url(absolute, allowed_domains):
            yield absolute


# загрузка HTML страницы
def fetch_html(url: str, timeout: float, insecure_tls: bool) -> tuple[str, dict[str, str]]:
    """
    ыыполняет HTTP-запрос:
    - проверяет Content-Type == text/html
    - декодирует страницу
    - возвращает HTML и заголовки
    """

    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (compatible; StudentCrawler/1.0; +https://example.org)"
            ),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ru,en;q=0.8",
        },
    )

    context = None
    if insecure_tls:
        # отключаем проверку SSL (если проблемы с сертификатами)
        context = ssl._create_unverified_context()

    with urlopen(request, timeout=timeout, context=context) as response:
        content_type = response.headers.get_content_type().lower()

        # принимаем только HTML
        if content_type != "text/html":
            raise ValueError(f"Unsupported content-type: {content_type}")

        charset = response.headers.get_content_charset() or "utf-8"
        raw = response.read()
        html = raw.decode(charset, errors="replace")

        headers = dict(response.headers.items())

    return html, headers


# основной алгоритм обхода (BFS)
def crawl(
        seeds_file: Path,
        output_dir: Path,
        max_pages: int,
        delay: float,
        timeout: float,
        insecure_tls: bool,
) -> None:
    """
    алгоритм:
    - читаем seed URL
    - запускаем BFS-обход
    - скачиваем страницы
    - сохраняем HTML
    - формируем index.txt
    """

    seeds = read_seed_urls(seeds_file)
    if not seeds:
        raise ValueError("No valid seed URLs found")

    allowed_domains = {urlsplit(url).netloc for url in seeds}

    queue: deque[str] = deque(seeds)  # очередь ссылок
    queued = set(seeds)  # уже добавленные в очередь
    visited: set[str] = set()  # уже посещенные

    pages_dir = output_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    index_path = output_dir / "index.txt"

    saved_count = 0

    with index_path.open("w", encoding="utf-8") as index_file:
        while queue and saved_count < max_pages:
            current_url = queue.popleft()

            if current_url in visited:
                continue

            visited.add(current_url)

            # загрузка страницы
            try:
                html, headers = fetch_html(
                    current_url,
                    timeout=timeout,
                    insecure_tls=insecure_tls,
                )
            except Exception as exc:
                print(f"[skip] {current_url} ({exc})", file=sys.stderr)
                continue

            # проверка языка
            if not is_russian_page(headers, html):
                print(f"[skip] {current_url} (non-ru page)", file=sys.stderr)
                continue

            # сохраняем страницу
            saved_count += 1
            file_name = f"{saved_count:04d}.txt"
            file_path = pages_dir / file_name
            file_path.write_text(html, encoding="utf-8")

            # пишем в индекс
            index_file.write(f"{saved_count:04d}\t{current_url}\n")
            index_file.flush()

            print(f"[saved] {saved_count:04d} {current_url}")

            # добавляем новые ссылки в очередь
            for link in extract_links(current_url, html, allowed_domains):
                if link not in visited and link not in queued:
                    queue.append(link)
                    queued.add(link)

            if delay > 0:
                time.sleep(delay)

    # проверка минимального количества страниц
    if saved_count < max_pages:
        raise RuntimeError(
            f"Crawler finished with {saved_count} pages; requested {max_pages}"
        )

    print(f"[done] Saved {saved_count} pages to {output_dir}")


# парсинг аргументов CLI
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download Russian HTML pages and build index.txt"
    )

    parser.add_argument(
        "--seeds",
        type=Path,
        default=Path("seeds.txt"),
        help="Path to a file with seed URLs",
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("crawl_output"),
        help="Directory for pages/ and index.txt",
    )

    parser.add_argument(
        "--max-pages",
        type=int,
        default=100,
        help="Minimum number of pages to download",
    )

    parser.add_argument(
        "--delay",
        type=float,
        default=0.2,
        help="Delay between successful page downloads (seconds)",
    )

    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Request timeout in seconds",
    )

    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS certificate verification",
    )

    return parser.parse_args()


# точка входа
def main() -> int:
    args = parse_args()

    try:
        crawl(
            seeds_file=args.seeds,
            output_dir=args.output_dir,
            max_pages=args.max_pages,
            delay=args.delay,
            timeout=args.timeout,
            insecure_tls=args.insecure,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
