# Краулер для выкачки 100+ русскоязычных HTML-страниц, Тихонова Варвара Вадимовна, гр. 11-204

## Что делает

* Берёт список URL из файла `seeds.txt`.
* Скачивает только те страницы, у которых `Content-Type: text/html`.
* Проверяет, что страница на русском языке (`Content-Language` или `lang="ru"` в HTML).
* Сохраняет каждую страницу в отдельный текстовый файл вместе с HTML-разметкой (`pages/0001.txt`, `0002.txt`, ...).
* Формирует файл `index.txt`, где указано соответствие `номер файла -> URL`.

## Запуск

```bash
python3 crawler.py --seeds seeds.txt --output-dir crawl_output --max-pages 100
```

## Структура результата

```text
crawl_output/
  index.txt
  pages/
    0001.txt
    0002.txt
    ...
```

## Архив с выкачкой

```bash
tar -czf crawl_output.tar.gz crawl_output
```
