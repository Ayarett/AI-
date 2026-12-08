# AI Ұстаз
Автор: Тұрсынқұл Аружан. Бэкенд — Python 3.9+ (`server.py`), база — Postgres (или SQLite для разработки), фронтенд — один файл `static/index.html`.

## Запуск локально
    pip install -r requirements.txt
    export GEMINI_API_KEY=...        # без ключа ИИ-функции вернут 503
    python3 server.py                # http://localhost:8000
    python3 test.py                  # тесты API (вход, роли, изоляция данных)
    python3 test_ai.py               # тесты ИИ-части на поддельном сервере (ключ не нужен)
    python3 test_sources.py          # проверка официальных ТУП и поиска по импортированной базе

## Переменные окружения
| Имя | Назначение |
|---|---|
| `GEMINI_API_KEY` | ключ Google Gemini API (только на сервере) |
| `DATABASE_URL` | строка подключения Postgres (Neon/Supabase). **Без неё данные на бесплатном Render стираются при перезапуске** |
| `AI_MODEL` | основная модель Gemini для диагностики, планов и материалов (по умолчанию `gemini-3.5-flash-lite`) |
| `AI_MODEL_FAST` | модель чата (по умолчанию совпадает с `AI_MODEL`) |
| `AI_FALLBACK_MODEL` | резервная модель при недоступности основной (по умолчанию `gemini-3.6-flash`) |
| `PORT`, `DB_PATH`, `KB_PATH` | порт, файл SQLite, файл базы знаний |
| `GEMINI_API_BASE_URL` | необязательный URL совместимого Gemini API endpoint; обычно не задаётся |

По текущему официальному графику Google `gemini-2.5-flash` перенаправлен на
`gemini-3.5-flash-lite`, а `gemini-2.0-flash` отключён с 1 июня 2026 года.
Поэтому значения по умолчанию используют рабочую рекомендуемую пару
`gemini-3.5-flash-lite` / `gemini-3.6-flash`. См. [статус моделей и график
отключения](https://ai.google.dev/gemini-api/docs/deprecations).
Google AI Studio API keys may have free-tier quotas; availability and limits
depend on the account/region and can change. Over-quota responses try the
configured fallback model.

Для Render используйте Blueprint `render.yaml` (Python 3.12, `python server.py`,
health check `/healthz`). Перед деплоем задайте `DATABASE_URL` внешней
PostgreSQL-базы и `GEMINI_API_KEY` в Render Environment; Blueprint намеренно
не содержит секретов и не создаёт платную базу автоматически. Если `DATABASE_URL`
не задан, приложение использует SQLite, который не является постоянным
хранилищем на Render. Бесплатный web service может засыпать.

## Ответы по источникам
`data/knowledge.json` — 8 173 фрагмента ТУП по приказу № 399 для 112
сочетаний приложений, языков обучения и предметов из `data/tup_catalog.json`;
записи содержат раздел, тему, текст и ссылку на первоисточник.
Перед каждым ответом сервер ищет подходящие фрагменты по предмету, классу и вопросу, передаёт их ИИ с жёсткими правилами
(«только из источников, со ссылкой [1], иначе скажи, что в программе этого нет») и показывает ученику список источников.
Если материалов по предмету нет, ученик видит предупреждение, а ИИ не выдумывает источников.

Добавить документ:
    python3 tools/add_source.py programma.txt --subject math --grades 5 --lang ru \
        --title "Типовая учебная программа по математике, 5–6 классы" --url https://adilet.zan.kz/...
(`--subject` — id из `data/curriculum.json`; принимает .txt/.md/.pdf). Темы из базы появляются в выпадающем списке при выборе предмета.

Обновить ТУП из официального Adilet: сначала запустите
`python tools/import_tup.py --dry-run`, проверьте результат, затем
`python tools/import_tup.py`. При недоступности Adilet используйте только
сохранённые HTML-снимки официальных страниц; импортёр прерывает работу, если
предмет или класс в заголовке не совпадает с каталогом. Не заполняйте
неподтверждённые пробелы вручную.

## Структура
- `server.py` — вход (PBKDF2, HttpOnly-сессии на 30 дней), роли, лимиты, потоковый чат, поиск по источникам, PPTX, диагностика, расписание, материалы
- `static/index.html` — интерфейс kk/ru, кабинеты ученика и учителя, два учителя-маскота (по 3 варианта)
- `tools/add_source.py` — загрузка программ в базу знаний
- `FEATURE_STATUS.md`, `curriculum_audit.md`, `curriculum_validation.md` — что реально проверено
