# Индивидуальная карточка сдачи ЛР7 — Шереметов Мурат

- **Студент, группа, команда, GitHub:** Шереметов Мурат Олегович, Т26УПМО-Т.МО41, команда №4, @Sheremgato.
- **Версии:** командный tag ЛР6 `lr6-v1` — `1d79ba589e274ac1c77ac21f8dd741145054acf4`; база ЛР7 `9d9d0171a6ae5596a9f6c0a9a10469f848ebb51f`. Код и проверенный образ — `c4c55ce7b2004c74e710bd8fc50da0f2830e92d9`. Образ `mlops-housing-price:lr7-c4c55ce`, ID `sha256:505bb0943491fdd1db8c3a2f832911955f9e22e0d176de0e611aeab04071e2cc`; OCI label revision совпадает с commit кода.
- **Роль:** Model lifecycle engineer. В ЛР6 проверял запущенный контейнер через smoke test; в ЛР7 изменяю правила старта сервиса при отсутствии и повреждении модельного файла.
- **Issue и критерий:** [#65](https://github.com/haiksarg/T26_MLOps/issues/65). Без файла процесс работает: `/healthz` — 200, `/readyz` и `/predict` — 503 `not_ready`. С существующим поврежденным файлом процесс прекращает запуск до обслуживания запросов, причина видна в логе.
- **Личный артефакт:** [lifespan в API](../../src/housing_price/api.py), [тесты готовности](../../tests/api/test_readiness.py), раздел «Жизненный цикл модели» и таблицы совместимости и рисков в [контракте API](../api.md). Ветка `feat/issue-65-model-lifespan`, целевая ветка PR — `haiksarg:mourberg`; работа и карточка входят в одну ветку.
- **Вклад:** перед загрузкой проверяется `path.is_file()`. Отсутствующий файл оставляет `bundle=None` и WARNING; `BundleError` для существующего файла записывается в ERROR и повторно выбрасывается до `yield`. Endpoint’ы и схемы ответов сохранены. Вместо общего поведения ЛР6 для всех неисправных файлов теперь проверяются две разные ветки жизненного цикла.
- **Инженерное решение и альтернатива:** модель загружается один раз в lifespan, запросы используют готовый bundle. Прежняя альтернатива — принимать запросы с 503 даже при поврежденном артефакте — скрывала неудачную поставку модели за работающим процессом. Для отсутствующего файла режим 503 сохранен по заданию.
- **Риск и тест:** пять существующих некорректных файлов — поврежденные байты, пустой файл, неполный словарь, список и другой `format_version` — должны прерывать старт через `BundleError` и оставлять ERROR с путем и причиной. Два случая отсутствующего файла проверяют 503, `error_code` и совпадение request ID в заголовке и теле. Дополнительно проверены рабочая модель, WARNING при отсутствии и однократная загрузка при нескольких запросах.
- **Проверки:** исходная версия — **354 passed**. После правки — **66** тестов API и **356 passed** в полном наборе на macOS и при Docker-сборке, Ruff без замечаний. В `test_readiness.py` **10** случаев. Пять новых ожиданий отказа старта падали до изменения lifespan и проходят после него. Одно прежнее предупреждение MLflow/SQLAlchemy сохранено.
- **Контейнер:** с исправной моделью Compose дождался `healthy`; `/readyz` и `/predict` — 200, прогноз `446816.70966752135`, request ID `lr7-container-valid` в теле и заголовке. При повреждении файла процесс вернул **3**, в логе `Application startup failed`. При отсутствии файла процесс остался `running`, healthcheck стал `unhealthy`, `/healthz` — 200, `/readyz` и `/predict` — 503 `not_ready`. Временные контейнеры после проверок удалены.
- **Defect injection:** заранее выбран `tests/api/test_readiness.py::test_missing_model_is_not_ready[readyz]`. В незакоммиченной версии из `ready()` временно удалена проверка `api.state.bundle is None`. Ожидался 200 вместо 503; именно это получено. Прогон `tests/api` дал **2 failed, 64 passed**, включая названный тест. API восстановлен через `git restore` побайтно; повторный запуск выбранного теста — **1 passed**. Дефект в commit не попал.
- **Диагностика:** при отсутствии файла status 503, `error_code=not_ready`; для `/readyz` request ID `lr7-missing-readyz`, для `/predict` — `lr7-missing-predict`, в каждом случае body совпал с `X-Request-ID`. При повреждении запросы не обслуживаются, поэтому HTTP status и request ID не создаются: диагностируются код завершения 3, `BundleError` и ERROR-лог запуска. Полезные фрагменты ниже.
- **Совместимость одного изменения:** отказ старта при поврежденной модели намеренно меняет эксплуатационное поведение: вместо работающего процесса с 503 получаем завершившийся процесс. Развертывание должно учитывать `exited` и восстанавливать артефакт перед перезапуском. Для корректной и отсутствующей модели HTTP-контракт 0.3.0, схемы и коды ответов сохранены.
- **Локальный API:** с моделью после `dvc repro` `/healthz`, `/readyz`, `/predict` — 200; OpenAPI сообщает `0.3.0`, `/docs` — 200. MAE при подготовке модели и сборке — **33411.2**. Сгенерированные изменения `dvc.lock` восстановлены; данные, модель и временный дефект не входят в diff.
- **Использование ИИ и проверка:** ИИ использовался как вспомогательный инструмент при реализации и тестировании. Результаты подтверждены pytest, Ruff, DVC и запуском Docker.
- **Review:** PR Андрея по ЛР7 пока не опубликован; [#64](https://github.com/haiksarg/T26_MLOps/issues/64) — issue. После появления PR потребуется запуск его smoke-скрипта на настоящем API и содержательное опубликованное review. Мой PR проверяет @NGHtCONTROLA.

## Воспроизведение

```bash
python -m pytest -q tests/api
python -m pytest -q 'tests/api/test_readiness.py::test_missing_model_is_not_ready[readyz]'
export IMAGE_TAG=lr7-c4c55ce
# Образ уже собран из commit кода.
docker run --rm --entrypoint sh mlops-housing-price:$IMAGE_TAG -c 'printf broken > /tmp/bad.joblib; export MODEL_PATH=/tmp/bad.joblib; exec uvicorn housing_price.api:app --host 0.0.0.0 --port 8080'
# При отсутствии модели: порт 8081 должен быть свободен.
docker run -d --name lr7-nomodel -e MODEL_PATH=/tmp/absent.joblib -p 127.0.0.1:8081:8080 mlops-housing-price:$IMAGE_TAG
# Дождаться Application startup complete в docker logs lr7-nomodel, затем:
curl -i -H 'X-Request-ID: lr7-missing-readyz' http://127.0.0.1:8081/readyz
docker rm -f lr7-nomodel
```

Фактически полученные сигналы:

```text
ERROR:    ошибка загрузки модели: не удалось загрузить модель /tmp/bad.joblib: pop from empty list
housing_price.train.BundleError: не удалось загрузить модель /tmp/bad.joblib: pop from empty list
ERROR:    Application startup failed. Exiting.
process exit=3

GET /readyz: HTTP 503, X-Request-ID: lr7-missing-readyz
{"error_code":"not_ready","message":"модель не загружена","request_id":"lr7-missing-readyz","details":[]}

FAILED tests/api/test_readiness.py::test_missing_model_is_not_ready[readyz]
E assert 200 == 503
2 failed, 64 passed
# После восстановления: 1 passed
```
