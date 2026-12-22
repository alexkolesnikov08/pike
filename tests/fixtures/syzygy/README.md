# Syzygy тестовые фикстуры

Минимальный набор настоящих Syzygy WDL/DTZ таблиц (`.rtbw`/`.rtbz`, суммарно
~29 КБ) для unit- и UCI-smoke-тестов собственной реализации `src/syzygy.cpp`.
Большие таблицы в репозиторий не коммитятся.

Источник: примеры таблиц из исходного дистреба python-chess 1.11.2
(`src/data/syzygy/regular/`, локальный кэш пакета), используются только как
тестовые данные.

| Файл | Байт | SHA-256 |
|---|---:|---|
| `KQvK.rtbw` | 272 | `45c453e5113a714bd4ece1cb5ba78cf5d21dd8b06f89708675d164fbe9bd3b53` |
| `KQvK.rtbz` | 5328 | `ad20819e947f38bf06865a888dbde488ee4a34d2aa64b5727e1882313b1273a3` |
| `KRvK.rtbw` | 208 | `37f8601644113dc83be9822913d6ecf75e5c8b7eeb11b7689c38a3ff986d2a48` |
| `KRvK.rtbz` | 8272 | `9ce83c0f6204fcca761c4203a4644ad2993462749fa39ac27815a29dee740b20` |
| `KBvK.rtbw` | 80 | `bc0d8ab3560de9038460f0e8f61e3b7efd3e3d0327d19ae0387c0da7ddeb244d` |
| `KBvK.rtbz` | 80 | `6246c8a5c643eec9d4758d55ed843e31cc28a9b82a6f630c1c950d8b7755975b` |
| `KNvK.rtbw` | 80 | `9d3518b12df3d2006441df758bce31e961346e70a11920aaad75c647003bb6e7` |
| `KNvK.rtbz` | 80 | `0e49a0f2810a131c32fc14872e83044aa9810ce2c86df071851512077291fc25` |
| `KPvK.rtbw` | 7824 | `63ad9e15cd0f5e91e42e6f669a9f6116ae9f9eabd85757e9fb28d2be6074aed9` |
| `KPvK.rtbz` | 4176 | `f2469f063c9b5748b7b8a0e33d65e41be2090c397b4bcbedbeedbc5ff301b596` |
| `KBvKB.rtbw` | 1232 | `f0bfff470a9775c0f6693d7c1b73a0879cfed64f9b50cb56872cc15dbe8336ad` |
| `KBvKB.rtbz` | 80 | `104404c12c01bbeef4e9095a65cf1f98da6def2e106880b555371f3a8c7f54b6` |
| `KNvKN.rtbw` | 1168 | `290b5d295f531ac680e35a3295ff265e89da864fc0363b5d7aca928c8e38faf6` |
| `KNvKN.rtbz` | 80 | `540abbc141be6619646d1ad9cd3080c97e52eb599e3a5832974f93d2d5114f9d` |

`KBvKB.rtbz`/`KNvKN.rtbz`/`KBvK.rtbz`/`KNvK.rtbz` — крошечные пустые
(ничейные) DTZ-таблицы; для `KQvK`/`KRvK`/`KPvK` есть полноценные WDL и DTZ.
